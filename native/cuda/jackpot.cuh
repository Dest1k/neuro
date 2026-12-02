// SPDX-License-Identifier: MIT
#pragma once

#include <cuda_runtime_api.h>
#include <stdint.h>

// One thread per tile. `winner` is a device unsigned, already set to 0xFFFFFFFF.
// The smallest meeting tile index is stored with atomicMin. No allocation and
// no synchronization. The hash itself is not returned.
cudaError_t launch_jackpot_scan(const std::uint32_t* transcript, int tiles,
                                const std::uint8_t seed[32], const std::uint8_t bound[32],
                                unsigned* winner, cudaStream_t stream);
