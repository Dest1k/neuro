// SPDX-License-Identifier: MIT
#include "batch_sample.hpp"

#include <cassert>
#include <cstdio>

struct CUevent_st { int dummy; } tokens[2];
unsigned long long stamps[2] = {1'000'000, 1'500'000};

namespace {
int created = 0, recorded = 0, elapsed = 0, destroyed = 0, stream_syncs = 0;
}

extern "C" {
cudaError_t cudaEventCreate(cudaEvent_t* event) {
    assert(event && created < 2);
    *event = tokens + created++;
    return cudaSuccess;
}

cudaError_t cudaEventRecord(cudaEvent_t event, cudaStream_t stream) {
    assert(event && stream && recorded < 2);
    ++recorded;
    return cudaSuccess;
}

cudaError_t cudaEventElapsedTime(float* ms, cudaEvent_t first, cudaEvent_t last) {
    assert(ms && first == tokens && last == tokens + 1 && ++elapsed == 1);
    *ms = static_cast<float>(stamps[1] - stamps[0]) / 1'000'000;
    return cudaSuccess;
}

cudaError_t cudaEventDestroy(cudaEvent_t event) {
    assert(event);
    ++destroyed;
    return cudaSuccess;
}

cudaError_t cudaStreamSynchronize(cudaStream_t) {
    ++stream_syncs;
    return cudaSuccess;
}

const char* cudaGetErrorString(cudaError_t) { return "fake"; }
}

int main() {
    using neuro::host::BatchSample;
    auto stream = reinterpret_cast<cudaStream_t>(&stream_syncs);
    {
        BatchSample sample;
        sample.begin(stream);
        sample.copy_enqueued(stream);
        sample.pending_begin();
        sample.pending_end();
        sample.sync_begin();
        sample.sync_end();
        sample.finish();
        const auto timing = sample.result();
        assert(timing.index_gpu_ns == 500'000);
        assert(timing.pending_ns >= 0 && timing.sync_wait_ns >= 0);
        assert(timing.residual_ns == timing.sync_wait_ns - timing.index_gpu_ns);
        assert(created == 2 && recorded == 2 && elapsed == 1 && destroyed == 2);
        assert(stream_syncs == 0);
    }
    bool refused = false;
    try {
        BatchSample sample;
        sample.finish();
    } catch (const std::logic_error&) {
        refused = true;
    }
    assert(refused);
    assert(created == 2 && destroyed == 2 && stream_syncs == 0);
    std::puts("PASS batch index event instrumentation (fake CUDA)");
}
