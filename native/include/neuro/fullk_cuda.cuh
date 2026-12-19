#pragma once

#include "neuro/fullk.hpp"
#include <cuda_runtime_api.h>

namespace neuro::fullk {

// A[rows][4096] and Bt[cols][4096] are contiguous signed-byte device arrays.
// `transcript` has transcript_words(shape) uint32 entries. Optional final_c has
// rows*cols INT32 entries. This function performs no allocation or synchronization;
// its return value reports argument validation or immediate launch errors only.
// The caller must synchronize/check its stream before trusting either output.
// Invalid dimensions or null a/bt/transcript fail before any CUDA runtime call.
cudaError_t launch_fullk(const std::int8_t* a, const std::int8_t* bt,
                        std::uint32_t* transcript, std::int32_t* final_c,
                        Shape shape, cudaStream_t stream = nullptr);

// SM120 compact path, standard shape 1536x5120. NEURO_GB202GEO1 adds only
// 1536x6016 in isolated builds. Inputs use compact_layout.cuh and 16-byte alignment.
// Same output format and asynchronous completion contract as launch_fullk.
cudaError_t launch_packed_fullk(const std::int8_t* a, const std::int8_t* bt,
                               std::uint32_t* transcript, std::int32_t* final_c,
                               Shape shape, cudaStream_t stream = nullptr);

#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
// Query the production specialization on the current device. No kernel launch.
struct PackedKernelResources {
    const char* specialization = nullptr;
    cudaFuncAttributes attributes{};
    int threads_per_cta = 0;
    std::size_t dynamic_shared_bytes = 0;
    int max_cta_per_sm = 0;
};
cudaError_t packed_kernel_resources(PackedKernelResources& resources);
#endif

} // namespace neuro::fullk
