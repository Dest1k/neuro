// SPDX-License-Identifier: MIT
// Include inside fullk_kernel.cu's anonymous namespace after mma_16832 and ldmatrix_x4.
// A and Bt require 16-byte alignment. Pair=true additionally requires an 8-byte
// aligned transcript. Only launch whole CTAs with the exact grid described below.
// Group is the number of K32 fragments fetched before issuing their MMAs.

#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
__device__ __forceinline__ void fastk_copy16(unsigned dst, const std::int8_t* src) {
    asm volatile("cp.async.cg.shared.global [%0], [%1], 16;\n"
                 :: "r"(dst), "l"(src) : "memory");
}

template<int Rows, int Cols>
__device__ __forceinline__ void fastk_stage(
        unsigned dst, const std::int8_t* a, const std::int8_t* bt) {
    // Each lane moves one aligned 16-byte vector in each strip. A strip is
    // 16 or 32 rows, preserving the phase of the XOR swizzle every eight rows.
    constexpr int strip = (Rows * Cols / 32) / 8;
    static_assert(strip % 8 == 0 && Rows % strip == 0 && Cols % strip == 0);
    #pragma unroll
    for (int i = 0; i < Rows / strip; ++i)
        fastk_copy16(dst + i * strip * rank, a + i * strip * inner);
    #pragma unroll
    for (int i = 0; i < Cols / strip; ++i)
        fastk_copy16(dst + (Rows + i * strip) * rank, bt + i * strip * inner);
    asm volatile("cp.async.commit_group;\n" ::: "memory");
}
#endif

// dim3 grid(shape.cols / Cols, shape.rows / Rows), block = Rows * Cols / 32.
// 64x128 and 128x64 use 256 threads and 49152 static shared bytes.
// 64x64 uses 128 threads and 32768 static shared bytes. No dynamic shared memory.
template<int Rows = 64, int Cols = 128, int Group = 2, bool Pair = false>
__global__ __launch_bounds__(Rows * Cols / 32, 2)
void fullk_kernel_fast(const std::int8_t* a, const std::int8_t* bt,
                       std::uint32_t* transcript, std::int32_t* final_c, Shape shape) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
    static_assert((Rows == 64 && (Cols == 64 || Cols == 128)) ||
                  (Rows == 128 && Cols == 64));
    static_assert(rank == 128 && inner == 4096 && milestones == 32);
    static_assert(hash_rows == 8 && hash_cols == 16);
    static_assert(Group == 1 || Group == 2);
    constexpr int panel = (Rows + Cols) * rank;
    __shared__ __align__(16) std::int8_t smem[2 * panel];
    const unsigned base = static_cast<unsigned>(__cvta_generic_to_shared(smem));
    const int tid = static_cast<int>(threadIdx.x);
    const int warp = tid >> 5, lane = tid & 31;
    const int cta_m = static_cast<int>(blockIdx.y) * Rows;
    const int cta_n = static_cast<int>(blockIdx.x) * Cols;

    // Physical vector column = logical vector column XOR (row mod 8).
    // For any one 8-row ldmatrix submatrix each row uses different banks.
    const int copy_row = tid >> 3;
    const int copy_k = (tid & 7) * 16;
    const unsigned dst = base + copy_row * rank + (copy_k ^ ((copy_row & 7) * 16));
    const auto* a_src = a + (cta_m + copy_row) * inner + copy_k;
    const auto* b_src = bt + (cta_n + copy_row) * inner + copy_k;
    fastk_stage<Rows, Cols>(dst, a_src, b_src);

    // One warp owns 2 M16 x 4 N8 fragments. Its 32 registers per lane
    // accumulate over the entire 4096-wide dimension, without a milestone reset.
    const int warp_m = (warp / (Cols / 32)) * 32;
    const int warp_n = (warp % (Cols / 32)) * 32;
    const int row0 = cta_m + warp_m, col0 = cta_n + warp_n;
    const int tile_cols = shape.cols / hash_cols;
    const int tiles = (shape.rows / hash_rows) * tile_cols;
    auto* out = transcript + (row0 / hash_rows) * tile_cols + col0 / hash_cols;
    std::int32_t d[2][4][4] = {};

    // A submatrices order row halves first. Bt submatrices order K halves
    // first so words 0/1 and 2/3 are complete B operands for consecutive N8s.
    const int phase = (lane & 7) * 16;
    const int a_row = warp_m + (lane & 15);
    const int b_row = warp_n + (lane & 7) + ((lane >> 4) * 8);
    const int a_off = a_row * rank + (phase ^ ((lane >> 4) * 16));
    const int b_off = (Rows + b_row) * rank + (phase ^ (((lane >> 3) & 1) * 16));

    #pragma unroll 2
    for (int m = 0; m < milestones; ++m) {
        // Wait for this thread's copies, then the CTA. This same barrier
        // protects the old panel from being overwritten before its last read.
        asm volatile("cp.async.wait_group 0;\n" ::: "memory");
        __syncthreads();
        if (m + 1 < milestones) {
            fastk_stage<Rows, Cols>(dst + ((m + 1) & 1) * panel,
                                   a_src + (m + 1) * rank, b_src + (m + 1) * rank);
        }
        const unsigned cur = base + (m & 1) * panel;
        #pragma unroll
        for (int first = 0; first < rank / 32; first += Group) {
            std::uint32_t af[Group][2][4], bf[Group][2][4];
            #pragma unroll
            for (int s = 0; s < Group; ++s) {
                // XOR before adding cur. No 128-byte alignment of cur needed.
                const int k = (first + s) * 32;
                const unsigned ap = cur + (a_off ^ k);
                const unsigned bp = cur + (b_off ^ k);
                ldmatrix_x4(af[s][0], ap);
                ldmatrix_x4(bf[s][0], bp);
                ldmatrix_x4(af[s][1], ap + 16 * rank);
                ldmatrix_x4(bf[s][1], bp + 16 * rank);
            }
            #pragma unroll
            for (int s = 0; s < Group; ++s) {
                #pragma unroll
                for (int j = 0; j < 4; ++j) {
                    const int idx = (j & 1) * 2;
                    const std::uint32_t b[2] = {bf[s][j >> 1][idx], bf[s][j >> 1][idx + 1]};
                    mma_16832(d[0][j], af[s][0], b);
                    mma_16832(d[1][j], af[s][1], b);
                }
            }
        }

        std::uint32_t hash[4][2];
        #pragma unroll
        for (int i = 0; i < 4; ++i) {
            const int reg = (i & 1) * 2;
            #pragma unroll
            for (int j = 0; j < 2; ++j) {
                const auto& l = d[i >> 1][2 * j];
                const auto& r = d[i >> 1][2 * j + 1];
                const std::uint32_t word = std::uint32_t(l[reg]) ^ std::uint32_t(l[reg + 1])
                                         ^ std::uint32_t(r[reg]) ^ std::uint32_t(r[reg + 1]);
                hash[i][j] = __reduce_xor_sync(0xffffffffu, word);
            }
        }
        if (lane == 0) {
            #pragma unroll
            for (int i = 0; i < 4; ++i) {
                auto* p = out + m * tiles + i * tile_cols;
                if constexpr (Pair) {
                    asm volatile("st.global.v2.u32 [%0], {%1, %2};\n"
                                 :: "l"(p), "r"(hash[i][0]), "r"(hash[i][1]) : "memory");
                } else {
                    p[0] = hash[i][0];
                    p[1] = hash[i][1];
                }
            }
        }
    }

    if (final_c) {
        #pragma unroll
        for (int i = 0; i < 2; ++i) {
            #pragma unroll
            for (int j = 0; j < 4; ++j) {
                #pragma unroll
                for (int reg = 0; reg < 4; ++reg) {
                    const auto p = mma16832::d_coordinate(lane, reg);
                    final_c[(row0 + 16 * i + p.row) * shape.cols + col0 + 8 * j + p.col] =
                        d[i][j][reg];
                }
            }
        }
    }
#else
    asm volatile("trap;");
#endif
}
