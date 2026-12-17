// SPDX-License-Identifier: MIT
// Isolated NEURO compact candidate. Same signed MMA, lane permutation and
// K128 transcript boundaries as fullk_kernel_lane<128,128,1,false,2,true>.
namespace neuro::fullk {
namespace {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 900
template<bool Initial>
__device__ __forceinline__ void bt23_stage(unsigned bar, unsigned dst, const std::int8_t* a,
                                          unsigned dest_u, const bt23::Four* u) {
    // One CTA-wide 16 KiB basis transaction at startup. No dense Bt slab.
    if constexpr (Initial) {
        asm volatile("mbarrier.arrive.expect_tx.shared::cta.b64 _, [%0], 24576;"
                     :: "r"(bar) : "memory");
        asm volatile("cp.async.bulk.shared::cta.global.mbarrier::complete_tx::bytes "
                     "[%0], [%1], 16384, [%2];"
                     :: "r"(dest_u), "l"(u), "r"(bar) : "memory");
    } else {
        asm volatile("mbarrier.arrive.expect_tx.shared::cta.b64 _, [%0], 8192;"
                     :: "r"(bar) : "memory");
    }
    asm volatile("cp.async.bulk.shared::cta.global.mbarrier::complete_tx::bytes "
                 "[%0], [%1], 8192, [%2];"
                 :: "r"(dst), "l"(a), "r"(bar) : "memory");
}
#endif

template<bool Audit>
__global__ __launch_bounds__(128,3)
void bt23_kernel(const std::int8_t* __restrict__ a,
                 const bt23::Four* __restrict__ basis, const bt23::Select* __restrict__ pairs,
                 std::uint32_t* __restrict__ transcript, std::int32_t* __restrict__ final_c,
                 std::uint32_t* __restrict__ recovered) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 900
    static_assert(rank == bt23::R && inner == bt23::K && hash_rows == 8 && hash_cols == 16);
    constexpr int n = bt23::N;
    constexpr int tiles = (1536 / 8) * (n / 16);
    __shared__ __align__(512) std::int8_t panels[2 * 8192];
    __shared__ __align__(16) bt23::Four u[128 * 128 / 4];
    __shared__ __align__(16) unsigned long long bar[2];
    const unsigned base = static_cast<unsigned>(__cvta_generic_to_shared(panels));
    const unsigned bars = static_cast<unsigned>(__cvta_generic_to_shared(bar));
    const int tid = threadIdx.x, lane = tid & 31, warp = tid >> 5;
    const int cta_m = int(blockIdx.y * 2 + blockIdx.x % 2) * 128;
    const int cta_n = int(blockIdx.x / 2) * 128;
    const int wm = (warp >> 1) * 64, wn = (warp & 1) * 64;
    const int row0 = cta_m + wm + (lane >> 2) * 8;
    const int col0 = cta_n + wn + (lane & 3) * 16;
    auto* out = transcript + (row0 / 8) * (n / 16) + col0 / 16;
    const auto* src_a = a + cta_m * inner;
    const int ao = (wm + (lane & 15)) * 64 + ((((lane >> 1) & 3) ^ (lane >> 4)) * 16);
    if (tid == 0) {
        asm volatile("mbarrier.init.shared::cta.b64 [%0], 1;" :: "r"(bars) : "memory");
        asm volatile("mbarrier.init.shared::cta.b64 [%0], 1;" :: "r"(bars + 8) : "memory");
        asm volatile("fence.proxy.async.shared::cta;" ::: "memory");
        bt23_stage<true>(bars, base, src_a, static_cast<unsigned>(__cvta_generic_to_shared(u)),
                         basis + cta_n * rank / 4);
    }
    __syncthreads();
    std::int32_t d[32][4]{};
    #pragma unroll 1
    for (int m = 0; m < milestones; ++m) {
        #pragma unroll
        for (int half_k = 0; half_k < 2; ++half_k) {
            const int start = m * rank + half_k * 64;
            lanek_wait(bars + half_k * 8, m & 1);
            __syncthreads();
            if (tid == 0 && start + 64 < inner)
                bt23_stage<false>(bars + (1 - half_k) * 8, base + (1 - half_k) * 8192,
                                  src_a + (start + 64) * 128, 0, nullptr);
            #pragma unroll
            for (int first = 0; first < 2; ++first) {
                std::uint32_t af[4][4];
                const unsigned ap = base + half_k * 8192 + (ao ^ (first * 32));
                const int k4 = (start + first * 32) / 4 + (lane & 3);
                const auto lo = pairs[k4], hi = pairs[k4 + 4];
                #pragma unroll
                for (int i = 0; i < 4; ++i)
                    ldmatrix_x4(af[i], ap + i * 16 * 64);
                #pragma unroll
                for (int p = 0; p < 2; ++p) {
                    const auto* slab = u + (wn + p * 32) * rank / 4;
                    std::uint32_t b[4][2]{};
                    bt23::fragment(slab, lane >> 2, lo, 0, b);
                    bt23::fragment(slab, lane >> 2, hi, 1, b);
                    #pragma unroll
                    for (int j = 0; j < 4; ++j) {
                        // Only the first CTA row and its first warp row own
                        // this snapshot. Every Bt word has exactly one writer.
                        if constexpr (Audit) {
                            if (cta_m == 0 && wm == 0) {
                                const int physical = cta_n + wn + p * 32 + j * 8 + (lane >> 2);
                                const int offset = compact::bt_row(physical) * (inner / 4) + k4;
                                recovered[offset] = b[j][0];
                                recovered[offset + 4] = b[j][1];
                            }
                        }
                        #pragma unroll
                        for (int i = 0; i < 4; ++i)
                            mma_16832(d[8 * i + p * 4 + j], af[i], b[j]);
                    }
                }
            }
        }
        out[m * tiles] = lanek_hash<false>(d);
    }
    if (final_c) {
        #pragma unroll
        for (int i = 0; i < 4; ++i) {
            #pragma unroll
            for (int j = 0; j < 8; ++j) {
                #pragma unroll
                for (int r = 0; r < 4; ++r)
                    final_c[(row0 + 2 * i + (r >> 1)) * n + col0 + 2 * j + (r & 1)] = d[8*i+j][r];
            }
        }
    }
#else
    asm volatile("trap;");
#endif
}
} // namespace
} // namespace neuro::fullk
