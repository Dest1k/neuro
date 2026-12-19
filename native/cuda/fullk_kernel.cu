#include "neuro/fullk_cuda.cuh"
#include "neuro/mma_layout.hpp"

#include <cstdint>
#include <cuda_runtime.h>


namespace neuro::fullk {
namespace {

// Pack bytes explicitly: no alignment, strict-aliasing, or host-endianness
// assumptions are added to the input contract. K coordinates are contiguous
// for both A and the transposed storage Bt.
__device__ __forceinline__ std::uint32_t pack_four(const std::int8_t* values) {
    std::uint32_t word = 0;
    #pragma unroll
    for (int i = 0; i < 4; ++i) {
        word |= std::uint32_t(static_cast<std::uint8_t>(values[i])) << (8 * i);
    }
    return word;
}

// Staged panels are 16-byte aligned and every fragment coordinate starts on a
// 4-byte K boundary. One little-endian word matches pack_four.
__device__ __forceinline__ std::uint32_t load_shared_u32(const std::int8_t* values) {
    const unsigned address = static_cast<unsigned>(__cvta_generic_to_shared(values));
    std::uint32_t word;
    asm volatile("ld.shared.b32 %0, [%1];\n" : "=r"(word) : "r"(address));
    return word;
}

__device__ __forceinline__ void mma_16832(
    std::int32_t (&d)[4], const std::uint32_t (&a)[4], const std::uint32_t (&b)[2]) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
    asm volatile(
        "mma.sync.aligned.m16n8k32.row.col.s32.s8.s8.s32 "
        "{%0, %1, %2, %3}, {%4, %5, %6, %7}, {%8, %9}, {%0, %1, %2, %3};\n"
        : "+r"(d[0]), "+r"(d[1]), "+r"(d[2]), "+r"(d[3])
        : "r"(a[0]), "r"(a[1]), "r"(a[2]), "r"(a[3]), "r"(b[0]), "r"(b[1]));
#else
    asm volatile("trap;");
#endif
}

// One complete warp owns a 16x16 output region. This is a finite correctness
// kernel: 32 milestones, four K32 steps per milestone, two N8 MMAs per step.
// Accumulators intentionally remain live across every K32 step and milestone.
__global__ __launch_bounds__(32)
void fullk_kernel(const std::int8_t* a, const std::int8_t* bt,
                 std::uint32_t* transcript, std::int32_t* final_c, Shape shape) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
    const int lane = static_cast<int>(threadIdx.x);
    const int row_base = static_cast<int>(blockIdx.y) * 16;
    const int col_base = static_cast<int>(blockIdx.x) * 16;
    const int tile_cols = shape.cols / hash_cols;
    const int tiles = (shape.rows / hash_rows) * tile_cols;
    const int upper_tile = (row_base / hash_rows) * tile_cols + col_base / hash_cols;
    std::int32_t left[4] = {}, right[4] = {};

    #pragma unroll 1
    for (int milestone = 0; milestone < milestones; ++milestone) {
        #pragma unroll
        for (int segment = 0; segment < rank / 32; ++segment) {
            const int k_base = milestone * rank + segment * 32;
            std::uint32_t a_frag[4], b_left[2], b_right[2];
            #pragma unroll
            for (int word = 0; word < 4; ++word) {
                const auto p = mma16832::a_coordinate(lane, word, 0, k_base);
                a_frag[word] = pack_four(a + (row_base + p.row) * inner + p.col);
            }
            #pragma unroll
            for (int word = 0; word < 2; ++word) {
                const auto p = mma16832::b_coordinate(lane, word, 0, k_base);
                b_left[word] = pack_four(bt + (col_base + p.col) * inner + p.row);
                b_right[word] = pack_four(bt + (col_base + 8 + p.col) * inner + p.row);
            }
            mma_16832(left, a_frag, b_left);
            mma_16832(right, a_frag, b_right);
        }

        // Each lane contributes four values from the upper and lower 8x16
        // regions. Full-mask XOR butterflies cover all 128 values in each tile.
        std::uint32_t upper = std::uint32_t(left[0]) ^ std::uint32_t(left[1])
                            ^ std::uint32_t(right[0]) ^ std::uint32_t(right[1]);
        std::uint32_t lower = std::uint32_t(left[2]) ^ std::uint32_t(left[3])
                            ^ std::uint32_t(right[2]) ^ std::uint32_t(right[3]);
        #pragma unroll
        for (int delta = 16; delta > 0; delta /= 2) {
            upper ^= __shfl_xor_sync(0xffffffffu, upper, delta);
            lower ^= __shfl_xor_sync(0xffffffffu, lower, delta);
        }
        if (lane == 0) {
            transcript[milestone * tiles + upper_tile] = upper;
            transcript[milestone * tiles + upper_tile + tile_cols] = lower;
        }
    }

    if (final_c) {
        #pragma unroll
        for (int reg = 0; reg < 4; ++reg) {
            const auto p = mma16832::d_coordinate(lane, reg);
            final_c[(row_base + p.row) * shape.cols + col_base + p.col] = left[reg];
            final_c[(row_base + p.row) * shape.cols + col_base + 8 + p.col] = right[reg];
        }
    }
#else
    asm volatile("trap;");
#endif
}

// Shapes that are multiples of 64 stage one milestone (K=128) of a 64x64
// output tile in shared memory, then run the same per-warp MMA and transcript
// mapping. A and Bt are otherwise reread from global memory once per 16-wide
// neighbor. Fragments leave shared memory through ldmatrix.x4, so a K32 step
// issues two wide loads instead of eight scalar ones; profiling showed the
// kernel was MIO-queue bound rather than L2 bound. This is not a persistent
// kernel and it does not change the launch contract. Other shapes keep the
// direct kernel, including the 32x48 gold.
constexpr int kStageRows = 64;
constexpr int kStageCols = 64;
constexpr int kStageK = rank;
// 128 payload bytes plus 16 of padding. A 128-byte stride lands every row on
// the same shared bank; 144 shifts successive rows by four banks.
constexpr int kStageStride = kStageK + 16;
constexpr int kStageThreads = (kStageRows / 16) * (kStageCols / 16) * 32;
static_assert(kStageThreads == 512, "staged full-K block covers one uint4 per thread");
static_assert(kStageStride % 16 == 0, "staged rows stay 16-byte aligned");

__device__ __forceinline__ void stage_aligned_panel(
    std::int8_t* tile, const std::int8_t* matrix, int origin, int k_base) {
    constexpr int bytes = 16;
    const int packed = static_cast<int>(threadIdx.x) * bytes;
    const int row = packed / kStageK;
    const int col = packed % kStageK;
    const std::int8_t* src = matrix + (static_cast<std::size_t>(origin + row) * inner
                                        + static_cast<std::size_t>(k_base + col));
    *reinterpret_cast<uint4*>(tile + row * kStageStride + col) = *reinterpret_cast<const uint4*>(src);
}

// ldmatrix consumes one 8x16 shared tile per lane group, so a 16x32 A panel
// needs a single x4 instruction instead of four scalar shared loads, and the
// 16x32 B panel of both n8 halves fits one x4 as well. The measured kernel is
// MIO-queue bound, so wider shared loads attack the dominant stall directly.
__device__ __forceinline__ void ldmatrix_x4(std::uint32_t* r, std::uint32_t address) {
    asm volatile("ldmatrix.sync.aligned.m8n8.x4.shared.b16 {%0, %1, %2, %3}, [%4];\n"
                 : "=r"(r[0]), "=r"(r[1]), "=r"(r[2]), "=r"(r[3])
                 : "r"(address));
}

__global__ __launch_bounds__(kStageThreads)
void fullk_kernel_staged(const std::int8_t* a, const std::int8_t* bt,
                         std::uint32_t* transcript, std::int32_t* final_c, Shape shape) {
#if defined(__CUDA_ARCH__) && __CUDA_ARCH__ >= 800
    constexpr int warps_per_side = kStageRows / 16;
    const int lane = static_cast<int>(threadIdx.x) & 31;
    const int warp = static_cast<int>(threadIdx.x) >> 5;
    const int warp_row = warp / warps_per_side;
    const int warp_col = warp % warps_per_side;
    const int block_row = static_cast<int>(blockIdx.y) * kStageRows;
    const int block_col = static_cast<int>(blockIdx.x) * kStageCols;
    const int row_base = block_row + warp_row * 16;
    const int col_base = block_col + warp_col * 16;
    const int tile_cols = shape.cols / hash_cols;
    const int tiles = (shape.rows / hash_rows) * tile_cols;
    const int upper_tile = (row_base / hash_rows) * tile_cols + col_base / hash_cols;
    __shared__ __align__(16) std::int8_t stage_a[kStageRows * kStageStride];
    __shared__ __align__(16) std::int8_t stage_b[kStageCols * kStageStride];
    std::int32_t left[4] = {}, right[4] = {};

    const int a_tile = lane >> 3;
    const int a_row = warp_row * 16 + ((a_tile & 1) << 3) + (lane & 7);
    const int b_row = warp_col * 16 + ((lane >> 4) << 3) + (lane & 7);
    const int b_k_group = ((lane >> 3) & 1) << 4;

    #pragma unroll 1
    for (int milestone = 0; milestone < milestones; ++milestone) {
        const int k_base = milestone * rank;
        stage_aligned_panel(stage_a, a, block_row, k_base);
        stage_aligned_panel(stage_b, bt, block_col, k_base);
        __syncthreads();
        #pragma unroll
        for (int segment = 0; segment < rank / 32; ++segment) {
            const int segment_k = segment * 32;
            std::uint32_t a_frag[4], b_frag[4];
            const std::uint32_t a_address = static_cast<std::uint32_t>(__cvta_generic_to_shared(
                stage_a + a_row * kStageStride + segment_k + ((a_tile >> 1) << 4)));
            const std::uint32_t b_address = static_cast<std::uint32_t>(__cvta_generic_to_shared(
                stage_b + b_row * kStageStride + segment_k + b_k_group));
            ldmatrix_x4(a_frag, a_address);
            ldmatrix_x4(b_frag, b_address);
            const auto& b_left = *reinterpret_cast<const std::uint32_t(*)[2]>(b_frag);
            const auto& b_right = *reinterpret_cast<const std::uint32_t(*)[2]>(b_frag + 2);
            mma_16832(left, a_frag, b_left);
            mma_16832(right, a_frag, b_right);
        }
        std::uint32_t upper = std::uint32_t(left[0]) ^ std::uint32_t(left[1])
                            ^ std::uint32_t(right[0]) ^ std::uint32_t(right[1]);
        std::uint32_t lower = std::uint32_t(left[2]) ^ std::uint32_t(left[3])
                            ^ std::uint32_t(right[2]) ^ std::uint32_t(right[3]);
        // All 32 lanes own four words of each tile and reach both reductions.
        upper = __reduce_xor_sync(0xffffffffu, upper);
        lower = __reduce_xor_sync(0xffffffffu, lower);
        if (lane == 0) {
            transcript[milestone * tiles + upper_tile] = upper;
            transcript[milestone * tiles + upper_tile + tile_cols] = lower;
        }
        __syncthreads();
    }

    if (final_c) {
        #pragma unroll
        for (int reg = 0; reg < 4; ++reg) {
            const auto p = mma16832::d_coordinate(lane, reg);
            final_c[(row_base + p.row) * shape.cols + col_base + p.col] = left[reg];
            final_c[(row_base + p.row) * shape.cols + col_base + 8 + p.col] = right[reg];
        }
    }
#else
    asm volatile("trap;");
#endif
}

#include "fullk_pipeline.cuh"
#include "fullk_lane.cuh"

} // namespace

#if defined(NEURO_GB202_O1_OBJECT)
// Only linked into the isolated paired probe. Export the O1 stub without
// defining another copy of the public production launch functions.
const void* gb202_o1_kernel() {
    return reinterpret_cast<const void*>(fullk_kernel_lane<128, 128, 1, false, 2, true>);
}
#else
cudaError_t launch_fullk(const std::int8_t* a, const std::int8_t* bt,
                        std::uint32_t* transcript, std::int32_t* final_c,
                        Shape shape, cudaStream_t stream) {
    if (!a || !bt || !transcript || !valid_shape(shape)) {
        return cudaErrorInvalidValue;
    }
    const bool aligned = reinterpret_cast<std::uintptr_t>(a) % 16 == 0
                      && reinterpret_cast<std::uintptr_t>(bt) % 16 == 0;
    // Natural vector alignment allows a pair of transcript words per store.
    if (aligned && reinterpret_cast<std::uintptr_t>(transcript) % 8 == 0 &&
        shape.rows >= 1024 && shape.cols >= 1024) {
        if (shape.cols == 1024) {
            fullk_kernel_fast<64, 64, 1, true><<<dim3(16, 16), 128, 0, stream>>>(
                a, bt, transcript, final_c, shape);
        } else if (!compact_panel(shape) && (shape.rows > 1024 || shape.cols == 16384)) {
            const dim3 stripe(shape.cols / 128 * 8, shape.rows / 1024);
            fullk_kernel_lane<128, 128, 2, false, 8><<<stripe, 128, 0, stream>>>(
                a, bt, transcript, final_c, shape);
        } else {
            // Twelve rows of CTAs in the compact profile. An eight-CTA
            // stripe here would omit the final 512 rows.
            const dim3 grid(shape.cols / 128, shape.rows / 128);
            fullk_kernel_lane<128, 128, 2, false><<<grid, 128, 0, stream>>>(
                a, bt, transcript, final_c, shape);
        }
        return cudaGetLastError();
    }
    if (aligned && shape.rows % kStageRows == 0 && shape.cols % kStageCols == 0) {
        const dim3 grid(static_cast<unsigned>(shape.cols / kStageCols),
                        static_cast<unsigned>(shape.rows / kStageRows));
        fullk_kernel_staged<<<grid, kStageThreads, 0, stream>>>(a, bt, transcript, final_c, shape);
        return cudaGetLastError();
    }
    const dim3 grid(static_cast<unsigned>(shape.cols / 16),
                    static_cast<unsigned>(shape.rows / 16));
    fullk_kernel<<<grid, 32, 0, stream>>>(a, bt, transcript, final_c, shape);
    return cudaGetLastError();
}

// Keep the direct CUDA launch and the optional query bound to the same
// working specialization. A caller requesting C always uses the full variant.
#define NEURO_PACKED_FULLK_KERNEL fullk_kernel_lane<128, 128, 1, false, 2, true>
#ifdef NEURO_STOREC42
#define NEURO_PACKED_WORKING_KERNEL \
    fullk_kernel_lane<128, 128, 1, false, 2, true, true, false>
#else
#define NEURO_PACKED_WORKING_KERNEL NEURO_PACKED_FULLK_KERNEL
#endif
#define NEURO_PACKED_FULLK_THREADS 128
#define NEURO_PACKED_FULLK_DYNAMIC_BYTES 0

#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
#define NEURO_KERNEL_TEXT_IMPL(...) #__VA_ARGS__
#define NEURO_KERNEL_TEXT(kernel) NEURO_KERNEL_TEXT_IMPL(kernel)
cudaError_t packed_kernel_resources(PackedKernelResources& resources) {
    const void* kernel = reinterpret_cast<const void*>(NEURO_PACKED_WORKING_KERNEL);
    resources.specialization = NEURO_KERNEL_TEXT(NEURO_PACKED_WORKING_KERNEL);
    resources.threads_per_cta = NEURO_PACKED_FULLK_THREADS;
    resources.dynamic_shared_bytes = NEURO_PACKED_FULLK_DYNAMIC_BYTES;
    auto status = cudaFuncGetAttributes(&resources.attributes, kernel);
    if (status != cudaSuccess) return status;
    return cudaOccupancyMaxActiveBlocksPerMultiprocessor(
        &resources.max_cta_per_sm, kernel, resources.threads_per_cta, resources.dynamic_shared_bytes);
}
#undef NEURO_KERNEL_TEXT
#undef NEURO_KERNEL_TEXT_IMPL
#endif

cudaError_t launch_packed_fullk(const std::int8_t* a, const std::int8_t* bt,
                               std::uint32_t* transcript, std::int32_t* final_c,
                               Shape shape, cudaStream_t stream) {
    if (!a || !bt || !transcript || !compact_panel(shape) ||
        reinterpret_cast<std::uintptr_t>(a) % 16 ||
        reinterpret_cast<std::uintptr_t>(bt) % 16 ||
        reinterpret_cast<std::uintptr_t>(transcript) % alignof(std::uint32_t) ||
        reinterpret_cast<std::uintptr_t>(final_c) % alignof(std::int32_t))
        return cudaErrorInvalidValue;
    // The two CTAs in a stripe share Bt. All twelve row blocks are covered.
    const dim3 stripe(shape.cols / 128 * 2, shape.rows / 256);
    // Stage one K32 register group at a time. Together with the packed
    // launch bound this permits three resident blocks per SM on SM120.
#ifdef NEURO_STOREC42
    if (final_c) {
        NEURO_PACKED_FULLK_KERNEL<<<stripe, NEURO_PACKED_FULLK_THREADS, NEURO_PACKED_FULLK_DYNAMIC_BYTES, stream>>>(
            a, bt, transcript, final_c, shape);
    } else
#endif
    {
        NEURO_PACKED_WORKING_KERNEL<<<stripe, NEURO_PACKED_FULLK_THREADS, NEURO_PACKED_FULLK_DYNAMIC_BYTES, stream>>>(
            a, bt, transcript, final_c, shape);
    }
    return cudaGetLastError();
}

#undef NEURO_PACKED_FULLK_DYNAMIC_BYTES
#undef NEURO_PACKED_FULLK_THREADS
#undef NEURO_PACKED_WORKING_KERNEL
#undef NEURO_PACKED_FULLK_KERNEL

#endif
} // namespace neuro::fullk
