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
ComputeReleaseHook hook = nullptr;

}  // namespace

void set_compute_release_hook(ComputeReleaseHook next) noexcept {
    std::lock_guard<std::mutex> lock(mutex);
    hook = next;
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

ComputeLease::ComputeLease() {
    std::unique_lock<std::mutex> lock(mutex);
    resume_cv.wait(lock, [] { return !suspended; });
    ++in_flight;
}

ComputeLease::~ComputeLease() {
    std::lock_guard<std::mutex> lock(mutex);
    if (in_flight > 0) --in_flight;
    if (in_flight == 0) idle_cv.notify_all();
}

}  // namespace neuro::host
