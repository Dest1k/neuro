// SPDX-License-Identifier: MIT
#pragma once

#if __has_include(<cuda_runtime.h>)
#include <cuda_runtime.h>
#else
extern "C" {
using cudaStream_t = struct CUstream_st*;
using cudaEvent_t = struct CUevent_st*;
using cudaError_t = int;
constexpr cudaError_t cudaSuccess = 0;
cudaError_t cudaEventCreate(cudaEvent_t*);
cudaError_t cudaEventRecord(cudaEvent_t, cudaStream_t);
cudaError_t cudaEventElapsedTime(float*, cudaEvent_t, cudaEvent_t);
cudaError_t cudaEventDestroy(cudaEvent_t);
const char* cudaGetErrorString(cudaError_t);
}
#endif

#include <array>
#include <chrono>
#include <cstdint>
#include <stdexcept>
#include <string>

namespace neuro::host {

struct BatchTiming {
    std::int64_t index_gpu_ns = 0;
    std::int64_t sync_wait_ns = 0;
    std::int64_t pending_ns = 0;
    std::int64_t residual_ns = 0;
};

class BatchSample {
    using Clock = std::chrono::steady_clock;
    std::array<cudaEvent_t, 2> events_{};
    Clock::time_point pending_begin_, pending_end_, sync_begin_, sync_end_;
    BatchTiming result_{};
    bool recording = false;
    bool finished = false;

    static void check(cudaError_t result, const char* operation) {
        if (result != cudaSuccess)
            throw std::runtime_error(std::string(operation) + ": " + cudaGetErrorString(result));
    }

    void release_all() noexcept {
        for (auto& event : events_) {
            if (event) cudaEventDestroy(event);
            event = nullptr;
        }
    }

public:
    BatchSample() = default;
    BatchSample(const BatchSample&) = delete;
    BatchSample& operator=(const BatchSample&) = delete;
    ~BatchSample() { release_all(); }

    void begin(cudaStream_t stream) {
        if (recording || finished) throw std::logic_error("batch sample already started");
        for (auto& event : events_) check(cudaEventCreate(&event), "create batch index event");
        check(cudaEventRecord(events_[0], stream), "record before batch index copy");
        recording = true;
    }

    void copy_enqueued(cudaStream_t stream) {
        if (!recording) throw std::logic_error("batch sample not started");
        check(cudaEventRecord(events_[1], stream), "record after batch index copy");
    }

    void pending_begin() { pending_begin_ = Clock::now(); }
    void pending_end() { pending_end_ = Clock::now(); }
    void sync_begin() { sync_begin_ = Clock::now(); }
    void sync_end() { sync_end_ = Clock::now(); }

    BatchTiming finish() {
        if (!recording) throw std::logic_error("batch sample not started");
        float elapsed_ms = 0;
        check(cudaEventElapsedTime(&elapsed_ms, events_[0], events_[1]),
              "measure batch index copy");
        const auto index = static_cast<std::int64_t>(elapsed_ms * 1'000'000);
        const auto wait = std::chrono::duration_cast<std::chrono::nanoseconds>(
            sync_end_ - sync_begin_).count();
        const auto pending = std::chrono::duration_cast<std::chrono::nanoseconds>(
            pending_end_ - pending_begin_).count();
        release_all();
        recording = false;
        result_ = {index, wait, pending, wait - index};
        finished = true;
        return result_;
    }

    const BatchTiming& result() const {
        if (!finished) throw std::logic_error("batch sample not finished");
        return result_;
    }
};

} // namespace neuro::host
