// SPDX-License-Identifier: MIT
// Include right after fullk_pipeline.cuh in the anonymous namespace of fullk_kernel.cu.
// Block = Rows*Cols/128 threads, grid = (shape.cols/Cols * Stripe, shape.rows/Rows / Stripe).
// Dispatch only for whole CTAs and 16-byte aligned A/Bt. No dynamic shared.
// Group=1 or 2 K32 fragments in registers. Tree selects a local XOR tree.
// Each lane owns an entire logical 8x16 transcript tile in its 128 accumulators.

#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
template<int Rows, int Cols>
__device__ __forceinline__ void lanek_stage(
        unsigned dst, const std::int8_t* a, const std::int8_t* bt, int row) {
    // At K64 each group of four adjacent lanes copies one physical row.
    // Permute the source addresses, preserving aligned contiguous destinations.
    // Each strip spans whole groups of eight rows, so the bank swizzle repeats.
    constexpr int strip = Rows * Cols / 128 / 4;
    static_assert(strip >= 8 && strip % 8 == 0);
    #pragma unroll
    for (int i = 0; i < Rows; i += strip) {
        const int p = i + row;
        if (i + strip <= Rows || p < Rows) {
            const int logical = (p & ~63) | ((p & 7) << 3) | ((p >> 3) & 7);
            fastk_copy16(dst + i * 64, a + logical * inner);
        }
    }
    #pragma unroll
    for (int i = 0; i < Cols; i += strip) {
        const int p = i + row;
        if (i + strip <= Cols || p < Cols) {
            const int logical = (p & ~63) | ((p & 6) << 3) | ((p >> 2) & 14) | (p & 1);
            fastk_copy16(dst + (Rows + i) * 64, bt + logical * inner);
        }
    }
    asm volatile("cp.async.commit_group;\n" ::: "memory");
}

__device__ __forceinline__ std::uint32_t lanek_xor3(
        std::uint32_t x, std::uint32_t y, std::uint32_t z) {
    std::uint32_t r;
    asm("lop3.b32 %0, %1, %2, %3, 0x96;" : "=r"(r) : "r"(x), "r"(y), "r"(z));
    return r;
}

template<bool Tree>
__device__ __forceinline__ std::uint32_t lanek_hash(const std::int32_t (&d)[32][4]) {
    if constexpr (Tree) {
        // Fourteen non-overlapping groups of nine, then words 126 and 127.
        // Sixty-three XOR3 instructions and one XOR2, no cross-lane exchange.
        std::uint32_t groups[14];
        #pragma unroll
        for (int g = 0; g < 14; ++g) {
            std::uint32_t terms[3];
            #pragma unroll
            for (int t = 0; t < 3; ++t) {
                const int n = 9 * g + 3 * t;
                terms[t] = lanek_xor3(d[n >> 2][n & 3],
                                      d[(n + 1) >> 2][(n + 1) & 3],
                                      d[(n + 2) >> 2][(n + 2) & 3]);
            }
            groups[g] = lanek_xor3(terms[0], terms[1], terms[2]);
        }
        const auto a = lanek_xor3(groups[0], groups[1], groups[2]);
        const auto b = lanek_xor3(groups[3], groups[4], groups[5]);
        const auto c = lanek_xor3(groups[6], groups[7], groups[8]);
        const auto e = lanek_xor3(groups[9], groups[10], groups[11]);
        const auto f = lanek_xor3(groups[12], groups[13], d[31][2]);
        return lanek_xor3(lanek_xor3(a, b, c), e, f) ^ std::uint32_t(d[31][3]);
    } else {
        std::uint32_t result = 0;
        #pragma unroll
        for (int i = 0; i < 32; ++i) {
            #pragma unroll
            for (int r = 0; r < 4; ++r)
                result ^= std::uint32_t(d[i][r]);
        }
        return result;
    }
}
#endif

template<int Rows = 128, int Cols = 128, int Group = 1, bool Tree = true, int Stripe = 1>
__global__ __launch_bounds__(Rows * Cols / 128, 1)
void fullk_kernel_lane(const std::int8_t* a, const std::int8_t* bt,
                       std::uint32_t* transcript, std::int32_t* final_c, Shape shape) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
    static_assert(Rows > 0 && Cols > 0 && Rows % 64 == 0 && Cols % 64 == 0);
    static_assert(Rows + Cols <= 384 && Rows * Cols <= 32768);
    static_assert(Group == 1 || Group == 2);
    static_assert(inner == 4096 && rank == 128 && milestones == 32);
    static_assert(hash_rows == 8 && hash_cols == 16);
    constexpr int panel = (Rows + Cols) * 64;
    __shared__ __align__(16) std::int8_t smem[2 * panel];
    const unsigned base = static_cast<unsigned>(__cvta_generic_to_shared(smem));
    const int tid = static_cast<int>(threadIdx.x);
    const int lane = tid & 31, warp = tid >> 5;
    // A group of Stripe consecutive CTAs shares a Bt panel. A 1024-row
    // stripe bounds the working set of A even on the tallest fields.
    static_assert(Stripe == 1 || Stripe == 8);
    const int cta_m = (blockIdx.y * Stripe + blockIdx.x % Stripe) * Rows;
    const int cta_n = (blockIdx.x / Stripe) * Cols;

    // The row parity chooses banks 0..15 vs 16..31. Bits 1 and 2 of
    // the row permute its four 16-byte vectors for conflict-free ldmatrix.
    const int copy_row = tid >> 2;
    const int k16 = (tid & 3) * 16;
    const unsigned dst = base + copy_row * 64 + (k16 ^ (((copy_row >> 1) & 3) * 16));
    const auto* src_a = a + cta_m * inner + k16;
    const auto* src_b = bt + cta_n * inner + k16;
    lanek_stage<Rows, Cols>(dst, src_a, src_b, copy_row);

    const int wm = (warp / (Cols / 64)) * 64;
    const int wn = (warp % (Cols / 64)) * 64;
    const int phase = ((lane >> 1) & 3) * 16;
    const int ar = wm + (lane & 15);
    const int br = Rows + wn + (lane & 7) + ((lane >> 4) * 8);
    const int ao = ar * 64 + (phase ^ ((lane >> 4) * 16));
    const int bo = br * 64 + (phase ^ (((lane >> 3) & 1) * 16));

    const int row0 = cta_m + wm + (lane >> 2) * hash_rows;
    const int col0 = cta_n + wn + (lane & 3) * hash_cols;
    const int tile_cols = shape.cols / hash_cols;
    const int tiles = (shape.rows / hash_rows) * tile_cols;
    auto* out = transcript + (row0 / hash_rows) * tile_cols + col0 / hash_cols;
    std::int32_t d[32][4] = {};

    #pragma unroll 1
    for (int m = 0; m < milestones; ++m) {
        #pragma unroll
        for (int half_k = 0; half_k < 2; ++half_k) {
            // Complete each thread's own copies. The CTA barrier also
            // retires every read of the panel about to be overwritten.
            asm volatile("cp.async.wait_group 0;\n" ::: "memory");
            __syncthreads();
            if (half_k == 0 || m + 1 < milestones) {
                const int next_k = m * rank + (half_k + 1) * 64;
                lanek_stage<Rows, Cols>(dst + (1 - half_k) * panel,
                                        src_a + next_k, src_b + next_k, copy_row);
            }
            const unsigned cur = base + half_k * panel;
            #pragma unroll
            for (int first = 0; first < 2; first += Group) {
                std::uint32_t af[Group][4][4], bf[Group][4][4];
                #pragma unroll
                for (int s = 0; s < Group; ++s) {
                    const int k = (first + s) * 32;
                    const unsigned ap = cur + (ao ^ k);
                    const unsigned bp = cur + (bo ^ k);
                    #pragma unroll
                    for (int i = 0; i < 4; ++i) {
                        ldmatrix_x4(af[s][i], ap + i * 16 * 64);
                        ldmatrix_x4(bf[s][i], bp + i * 16 * 64);
                    }
                }
                #pragma unroll
                for (int s = 0; s < Group; ++s) {
                    #pragma unroll
                    for (int j = 0; j < 8; ++j) {
                        const int pos = 2 * (j & 1);
                        const std::uint32_t b[2] = {bf[s][j >> 1][pos], bf[s][j >> 1][pos + 1]};
                        #pragma unroll
                        for (int i = 0; i < 4; ++i)
                            mma_16832(d[8 * i + j], af[s][i], b);
                    }
                }
            }
        }
        out[m * tiles] = lanek_hash<Tree>(d);
    }

    // Undo both permutations using D's register layout. Each M16 gives
    // two logical rows, each N8 a pair of adjacent logical columns.
    if (final_c) {
        #pragma unroll
        for (int i = 0; i < 4; ++i) {
            #pragma unroll
            for (int j = 0; j < 8; ++j) {
                #pragma unroll
                for (int r = 0; r < 4; ++r) {
                    final_c[(row0 + 2 * i + (r >> 1)) * shape.cols + col0 + 2 * j + (r & 1)] =
                        d[8 * i + j][r];
                }
            }
        }
    }
#else
    asm volatile("trap;");
#endif
}
