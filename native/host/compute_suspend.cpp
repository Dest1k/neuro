// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"

#include <condition_variable>
#include <mutex>

namespace neuro::host {
namespace {

std::mutex mutex;
std::condition_variable resume_cv;
std::condition_variable idle_cv;
bool suspended = false;
int in_flight = 0;
thread_local int depth = 0;
bool trim_pending = false;
ComputeReleaseHook hook = nullptr;

}  // namespace

void set_compute_release_hook(ComputeReleaseHook next) noexcept {
    std::lock_guard<std::mutex> lock(mutex);
    hook = next;
}

void trim_compute_buffers() {
    std::lock_guard<std::mutex> lock(mutex);
    if (in_flight) trim_pending = true;
    else if (hook) hook();
}

void suspend_compute() {
    std::unique_lock<std::mutex> lock(mutex);
    suspended = true;
    idle_cv.wait(lock, [] { return in_flight == 0; });
    if (hook) hook();
}

void resume_compute() {
    {
        std::lock_guard<std::mutex> lock(mutex);
        suspended = false;
    }
    resume_cv.notify_all();
}

bool compute_suspended() noexcept {
    std::lock_guard<std::mutex> lock(mutex);
    return suspended;
}

void await_compute_slot() {
    std::unique_lock<std::mutex> lock(mutex);
    resume_cv.wait(lock, [] { return !suspended; });
}

ComputeLease::ComputeLease(bool try_only) {
    if (!depth) {
        std::unique_lock<std::mutex> lock(mutex);
        if (try_only && suspended) return;
        resume_cv.wait(lock, [] { return !suspended; });
        ++in_flight;
    }
    entered = true;
    ++depth;
}

ComputeLease::~ComputeLease() {
    if (!entered || --depth) return;
    std::lock_guard<std::mutex> lock(mutex);
    if (--in_flight == 0) {
        if (trim_pending && hook) hook();
        trim_pending = false;
        idle_cv.notify_all();
    }
}

}  // namespace neuro::host
