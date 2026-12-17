#pragma once

#include <cuda_runtime_api.h>
#include <cstdint>

struct JackpotScan;

// Single launch parameter. Slot 0 denotes an implicit zero row.
// Other entries select one of 64 packed signal rows using 1-based indices.
struct CompactRows {
    std::uint8_t slot[1536];
};

// Fuses zero-B noisy A into `noisy` from a resident signal matrix.
// Caller provides scratch for inner*2 uint32 indices. Only packed_output
// uses the leading inner*2 bytes and leaves the rest untouched.
// `uniform` is caller-owned scratch of rows*rank int8 values.
// packed_output writes A in compact GEMM order. It requires a 1536-row
// CompactRows signal. The default output is always logical row-major.
// With packed_output, previous can supply a prior compact transcript to
// scan in the uniform launch. All pointers belong to the same stream.
// No allocation and no synchronization. rank must be 128 and inner 4096.
cudaError_t launch_fuse_noisy_a(const std::int8_t* signal, const std::uint8_t key[32],
                                const std::uint8_t label[32], int rows, int inner, int rank,
                                std::uint32_t* pairs, std::int8_t* uniform, std::int8_t* noisy,
                                cudaStream_t stream, const CompactRows* packed = nullptr,
                                bool packed_output = false, const JackpotScan* previous = nullptr);
