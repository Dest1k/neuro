// SPDX-License-Identifier: MIT
#pragma once

#include <cuda_runtime_api.h>

namespace neuro::compact {

// Each 128-row group has 64 consecutive K64 slabs. The two low bits of
// the vector index are XORed with physical row bits 1 and 2, exactly
// as in lanek_stage. Each 8192-byte slab is ready for a bulk copy.
__host__ __device__ inline constexpr int offset(int physical_row, int k) {
    return (physical_row & ~127) * 4096 + (k & ~63) * 128
         + (physical_row & 127) * 64 + ((k & 63) ^ (((physical_row >> 1) & 3) * 16));
}

// A swaps two 3-bit fields, so the permutation is its own inverse.
__host__ __device__ inline constexpr int a_row(int logical_row) {
    return (logical_row & ~63) | ((logical_row & 7) << 3) | ((logical_row >> 3) & 7);
}

// Bt preserves column pairs. Map from a physical slot to a logical row.
__host__ __device__ inline constexpr int bt_row(int physical_row) {
    return (physical_row & ~63) | ((physical_row & 6) << 3)
         | ((physical_row >> 2) & 14) | (physical_row & 1);
}

} // namespace neuro::compact
