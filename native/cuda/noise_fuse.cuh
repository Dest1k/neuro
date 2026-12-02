#pragma once

#include <cuda_runtime_api.h>
#include <stdint.h>

// Fuses zero-B noisy A into `noisy` from a resident signal matrix.
// `pairs` is caller-owned scratch of inner*2 uint32 values.
// `uniform` is caller-owned scratch of rows*rank int8 values.
// No allocation and no synchronization. rank must be 128 and inner 4096.
cudaError_t launch_fuse_noisy_a(const std::int8_t* signal, const std::uint8_t key[32],
                                const std::uint8_t label[32], int rows, int inner, int rank,
                                std::uint32_t* pairs, std::int8_t* uniform, std::int8_t* noisy,
                                cudaStream_t stream);
