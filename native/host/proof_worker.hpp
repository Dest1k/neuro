// SPDX-License-Identifier: MIT
#pragma once
#include <chrono>
#include <condition_variable>
#include <exception>
#include <functional>
#include <future>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <thread>
#include <utility>

namespace neuro::host {
// A single issuer owns the worker and keeps borrowed inputs alive until
// call returns. Mutable attempt data is exclusive to the stage during that
// time. The issuer services control only. No detached tasks or next attempt.
class ProofWorker final {
    const std::thread::id issuer = std::this_thread::get_id();
    const std::function<void()> service;
    std::mutex mu;
    std::condition_variable cv;
    std::packaged_task<void()> slot;
    std::exception_ptr service_failure;
    bool stopping = false, busy = false;
    std::thread thread;

    void loop() {
        for (;;) {
            std::packaged_task<void()> stage;
            {
                std::unique_lock<std::mutex> lock(mu);
                cv.wait(lock, [&]{ return stopping || slot.valid(); });
                if (!slot.valid()) return;
                stage.swap(slot);
            }
            stage();
        }
    }

public:
    explicit ProofWorker(std::function<void()> tick)
        : service(std::move(tick)), thread([this]{ loop(); }) {}
    ~ProofWorker() {
        {
            std::lock_guard<std::mutex> lock(mu);
            stopping = true;
        }
        cv.notify_one();
        thread.join();
    }
    ProofWorker(const ProofWorker&) = delete;
    ProofWorker& operator=(const ProofWorker&) = delete;

    // Sticky until shutdown. A failed reclaim must not turn a valid proof
    // into an error or cause another reclaim while verifying the same hit.
    std::exception_ptr control_error() const noexcept { return service_failure; }

    template<class F> auto call(F work) -> decltype(work()) {
        if (std::this_thread::get_id() != issuer || busy)
            throw std::logic_error("proof worker has one synchronous issuer");
        std::optional<decltype(work())> result;
        std::packaged_task<void()> stage([&]{ result.emplace(work()); });
        auto finished = stage.get_future();
        {
            std::lock_guard<std::mutex> lock(mu);
            if (stopping || slot.valid()) throw std::logic_error("proof slot unavailable");
            busy = true;
            stage.swap(slot);
        }
        cv.notify_one();
        if (!service_failure) {
            try {
                do {
                    service();
                } while (finished.wait_for(std::chrono::microseconds(250)) != std::future_status::ready);
            } catch (...) {
                service_failure = std::current_exception();
            }
        }
        // Also wait on stop, cancellation, EOF and control exceptions. The
        // stage cannot retain a borrowed reference beyond this rendezvous.
        finished.wait();
        busy = false;
        finished.get();
        return std::move(result.value());
    }
};
} // namespace neuro::host
