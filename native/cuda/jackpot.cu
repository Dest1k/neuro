// SPDX-License-Identifier: MIT
#include "jackpot.cuh"

namespace {

__global__ void jackpot_scan_kernel(JackpotScan scan) {
    const int tile = static_cast<int>(blockIdx.x * blockDim.x + threadIdx.x);
    if (tile < scan.tiles) scan_jackpot_tile(scan, tile);
}

}  // namespace

cudaError_t launch_jackpot_scan(const std::uint32_t* transcript, int tiles, const std::uint8_t seed[32],
                                const std::uint8_t bound[32], unsigned* winner, cudaStream_t stream) {
    if (!transcript || tiles < 1 || !seed || !bound || !winner) return cudaErrorInvalidValue;
    JackpotScan scan{transcript, winner, tiles, {}, {}};
    for (int byte = 0; byte < 32; ++byte) {
        scan.seed[byte] = seed[byte];
        scan.bound[byte] = bound[byte];
    }
    constexpr int threads = 256;
    const int blocks = (tiles + threads - 1) / threads;
    jackpot_scan_kernel<<<blocks, threads, 0, stream>>>(scan);
    return cudaGetLastError();
}
