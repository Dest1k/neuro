// SPDX-License-Identifier: MIT
#pragma once
#include "neuro/mining_cuda.hpp"
#if !defined(NEURO_PININDEX44) || !defined(NEURO_ROWPEND48)
#error "ROWPEND48 requires pinned single-index staging"
#endif
namespace neuro::host::detail {
// Synchronous under the CUDA cache mutex and compute lease. No CUDA, blocking,
// permit management or cache mutation. Caller owns and invalidates the forecast.
fullk::Result compute_pending_winner(const fullk::Input& input, int device,
                                     CudaSample* sample, HostSubmission* issue,
                                     void (*pending)(void*) noexcept, void* opaque);
}
