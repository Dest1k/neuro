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

#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 900
// One issuer for both input slabs. The single arrival and all 16384
// bytes must complete before any lane may consume this phase.
__device__ __forceinline__ void lanek_bulk(unsigned bar, unsigned dst,
        const std::int8_t* a, const std::int8_t* bt, int k) {
    asm volatile("mbarrier.arrive.expect_tx.shared::cta.b64 _, [%0], 16384;"
                 :: "r"(bar) : "memory");
    asm volatile("cp.async.bulk.shared::cta.global.mbarrier::complete_tx::bytes "
                 "[%0], [%1], 8192, [%2];"
                 :: "r"(dst), "l"(a + k * 128), "r"(bar) : "memory");
    asm volatile("cp.async.bulk.shared::cta.global.mbarrier::complete_tx::bytes "
                 "[%0], [%1], 8192, [%2];"
                 :: "r"(dst + 8192), "l"(bt + k * 128), "r"(bar) : "memory");
}

__device__ __forceinline__ void lanek_wait(unsigned bar, int parity) {
    int ready;
    do {
        asm volatile("{ .reg .pred p; mbarrier.try_wait.parity.shared::cta.b64 p, [%1], %2;"
                     " selp.b32 %0, 1, 0, p; }"
                     : "=r"(ready) : "r"(bar), "r"(parity) : "memory");
    } while (!ready);
}
#endif

template<int Rows = 128, int Cols = 128, int Group = 1, bool Tree = true,
         int Stripe = 1, bool Packed = false, bool Transcript = true
#ifdef NEURO_STOREC42
         , bool StoreFinalC = true
#endif
         >
__global__ __launch_bounds__(Rows * Cols / 128, Packed ? 3 : 1)
void fullk_kernel_lane(const std::int8_t* a, const std::int8_t* bt,
                       std::uint32_t* transcript, std::int32_t* final_c, Shape shape) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
    static_assert(Rows > 0 && Cols > 0 && Rows % 64 == 0 && Cols % 64 == 0);
    static_assert(Rows + Cols <= 384 && Rows * Cols <= 32768);
    static_assert(Group == 1 || Group == 2);
    static_assert(inner == 4096 && rank == 128 && milestones == 32);
    static_assert(hash_rows == 8 && hash_cols == 16);
    constexpr int panel = (Rows + Cols) * 64;
    __shared__ __align__(512) std::int8_t smem[2 * panel];
    const unsigned base = static_cast<unsigned>(__cvta_generic_to_shared(smem));
    const int tid = static_cast<int>(threadIdx.x);
    const int lane = tid & 31, warp = tid >> 5;
    // A group of Stripe consecutive CTAs shares a Bt panel. A 1024-row
    // stripe bounds the working set of A even on the tallest fields.
#if defined(NEURO_GB202_STRIPE_PAIR) && NEURO_GB202_STRIPE_PAIR
    static_assert(Stripe == 1 || Stripe == 8 || (Packed && (Stripe == 2 || Stripe == 3)));
    static_assert(!Packed || (Rows == 128 && Cols == 128 && (Stripe == 2 || Stripe == 3)));
    int cta_m, cta_n;
    if constexpr (Stripe == 3) {
        cta_m = (blockIdx.z * 3 + blockIdx.x) * Rows;
        cta_n = blockIdx.y * Cols;
    } else {
        cta_m = (blockIdx.y * Stripe + blockIdx.x % Stripe) * Rows;
        cta_n = (blockIdx.x / Stripe) * Cols;
    }
#else
    static_assert(Stripe == 1 || Stripe == 8 || (Packed && Stripe == 2));
    static_assert(!Packed || (Rows == 128 && Cols == 128 && Stripe == 2));
    const int cta_m = (blockIdx.y * Stripe + blockIdx.x % Stripe) * Rows;
    const int cta_n = (blockIdx.x / Stripe) * Cols;
#endif

    // The row parity chooses banks 0..15 vs 16..31. Bits 1 and 2 of
    // the row permute its four 16-byte vectors for conflict-free ldmatrix.
    const int copy_row = tid >> 2;
    const int k16 = (tid & 3) * 16;
    const unsigned dst = base + copy_row * 64 + (k16 ^ (((copy_row >> 1) & 3) * 16));
    const auto* src_a = a + cta_m * inner + (Packed ? 0 : k16);
    const auto* src_b = bt + cta_n * inner + (Packed ? 0 : k16);
#if __CUDA_ARCH__ >= 900
    __shared__ __align__(16) unsigned long long bar[2];
    const unsigned bars = static_cast<unsigned>(__cvta_generic_to_shared(bar));
    if constexpr (Packed) {
        if (tid == 0) {
            asm volatile("mbarrier.init.shared::cta.b64 [%0], 1;" :: "r"(bars) : "memory");
            asm volatile("mbarrier.init.shared::cta.b64 [%0], 1;" :: "r"(bars + 8) : "memory");
            asm volatile("fence.proxy.async.shared::cta;" ::: "memory");
            lanek_bulk(bars, base, src_a, src_b, 0);
        }
        __syncthreads();
    } else
#else
    if constexpr (Packed) {
        asm volatile("trap;");
        return;
    } else
#endif
    {
        lanek_stage<Rows, Cols>(dst, src_a, src_b, copy_row);
    }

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
            // Each buffer has its own barrier, advancing once per milestone.
            // Retire all reads of the opposite panel before overwriting it.
            const int next_k = m * rank + (half_k + 1) * 64;
            const bool more = half_k == 0 || m + 1 < milestones;
#if __CUDA_ARCH__ >= 900
            if constexpr (Packed) {
                lanek_wait(bars + half_k * 8, m & 1);
                __syncthreads();
                if (tid == 0 && more)
                    lanek_bulk(bars + (1 - half_k) * 8, base + (1 - half_k) * panel,
                               src_a, src_b, next_k);
            } else
#endif
            {
                asm volatile("cp.async.wait_group 0;\n" ::: "memory");
                __syncthreads();
                if (more)
                    lanek_stage<Rows, Cols>(dst + (1 - half_k) * panel,
                                            src_a + next_k, src_b + next_k, copy_row);
            }
            const unsigned cur = base + half_k * panel;
            #pragma unroll
            for (int first = 0; first < 2; first += Group) {
#if defined(NEURO_BTFRAG45) || defined(NEURO_AFRAG46)
                if constexpr (Packed && Group == 1 && Transcript && Stripe == 2 &&
                              Rows == 128 && Cols == 128) {
                    const int k = first * 32;
                    const unsigned ap = cur + (ao ^ k);
                    const unsigned bp = cur + (bo ^ k);
#ifdef NEURO_BTFRAG45
                    // Consume both column pairs of each Bt fragment before loading
                    // the next. The four A fragments serve all eight pairs.
                    std::uint32_t af[4][4];
                    #pragma unroll
                    for (int i = 0; i < 4; ++i)
                        ldmatrix_x4(af[i], ap + i * 16 * 64);
                    #pragma unroll
                    for (int p = 0; p < 4; ++p) {
                        std::uint32_t bf[4];
                        ldmatrix_x4(bf, bp + p * 16 * 64);
                        #pragma unroll
                        for (int q = 0; q < 2; ++q) {
                            const std::uint32_t b[2] = {bf[2 * q], bf[2 * q + 1]};
                            #pragma unroll
                            for (int i = 0; i < 4; ++i)
                                mma_16832(d[8 * i + 2 * p + q], af[i], b);
                        }
                    }
#else
                    // Keep all four Bt fragments. Reuse each A immediately
                    // across the eight column pairs of one accumulator row.
                    std::uint32_t bf[4][4];
                    #pragma unroll
                    for (int p = 0; p < 4; ++p)
                        ldmatrix_x4(bf[p], bp + p * 16 * 64);
                    #pragma unroll
                    for (int i = 0; i < 4; ++i) {
                        std::uint32_t af[4];
                        ldmatrix_x4(af, ap + i * 16 * 64);
                        #pragma unroll
                        for (int j = 0; j < 8; ++j) {
                            const int pos = 2 * (j & 1);
                            const std::uint32_t b[2] = {bf[j >> 1][pos], bf[j >> 1][pos + 1]};
                            mma_16832(d[8 * i + j], af, b);
                        }
                    }
#endif
                } else
#endif
                {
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
        }
        // The isolated GB202 control retains the final reduction and store.
        if (Transcript || m == milestones - 1) out[m * tiles] = lanek_hash<Tree>(d);
    }

#ifdef NEURO_STOREC42
    // Keep every milestone. Only the optional final matrix store is elided.
    static_assert(StoreFinalC || (Packed && Transcript));
    if constexpr (!StoreFinalC) return;
#endif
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
