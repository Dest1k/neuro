// SPDX-License-Identifier: MIT
// YIELD112: CPU-only yield test using the real compute_suspend lease.
// The panel and the cache mutex are models; no CUDA or hardware is involved.
#include "neuro/compute_suspend.hpp"

#include <atomic>
#include <condition_variable>
#include <functional>
#include <iostream>
#include <mutex>
#include <cstdlib>
#include <thread>
#include <utility>
#include <vector>

using namespace neuro::host;

namespace {

// Model of the resident-cache mutex in mining_cuda.cu. The real suspend hook
// takes this mutex from the suspending thread.
std::mutex cache_mutex;
std::atomic<bool> panel_finished{false};
std::atomic<bool> cache_exited{false};
std::atomic<bool> hook_entered{false};
std::atomic<bool> hook_cache_acquired{false};
std::atomic<bool> hook_saw_panel_finished{false};
std::atomic<bool> hook_saw_cache_exited{false};

void require(bool ok, const char* what) {
    if (!ok) {
        // A failed assertion may leave the other threads intentionally parked.
        std::cerr << "yield112 failed: " << what << std::endl;
        std::_Exit(EXIT_FAILURE);
    }
}

// Stand-in for release_for_suspend in mining_cuda.cu: it runs only after the
// last ComputeLease has ended, and it acquires the cache mutex.
void model_release_hook() noexcept {
    // Record entry before taking the cache lock. Waiting for the worker here
    // must not make a premature hook invocation look like a completed drain.
    hook_entered.store(true, std::memory_order_release);
    hook_saw_panel_finished.store(panel_finished.load(std::memory_order_acquire),
                                  std::memory_order_release);
    hook_saw_cache_exited.store(cache_exited.load(std::memory_order_acquire),
                                std::memory_order_release);
    std::lock_guard<std::mutex> lock(cache_mutex);
    hook_cache_acquired.store(true, std::memory_order_release);
}

struct Shared {
    std::mutex mutex;
    std::condition_variable cv;

    bool first_issued = false;
    bool may_check = false;
    bool stopped = false;
    bool panel_complete = false;
    bool first_batch_done = false;
    bool allow_resume = false;
    bool second_done = false;
    bool acknowledged = false;

    int issued = 0;
    int unfinished = 0;
    int completed = 0;
    int cancelled = 0;
    int last_issued = -1;
    int next_position = 0;
    std::vector<int> positions;
    std::thread::id executor_thread{};
    std::thread::id resumed_thread{};
};

// One live executor thread. Its first batch has positions 0 and 1. Position 0
// is issued; position 1 is planned but not yet issued when the yield begins.
// The same thread later resumes from position 2.
void executor(Shared& s) {
    {
        std::lock_guard<std::mutex> lock(s.mutex);
        s.executor_thread = std::this_thread::get_id();
    }

    {
        // This lease models the batch-wide lease in run_batch and
        // scan_cuda_batch. It is held across panel completion and stream drain.
        ComputeLease lease;
        {
            // This cache critical section is held while the panel is in flight.
            std::lock_guard<std::mutex> cache_lock(cache_mutex);
            {
                std::unique_lock<std::mutex> lock(s.mutex);
                s.issued = 1;
                s.unfinished = 1;
                s.last_issued = 0;
                s.next_position = 1;
                s.positions.push_back(0);
                s.first_issued = true;
                s.cv.notify_all();

                // The controller has to put the executor in this window before
                // allowing the next issuance decision.
                s.cv.wait(lock, [&] { return s.may_check; });

                if (compute_suspended()) {
                    // Do not issue position 1; it is consumed as cancelled and
                    // the next batch therefore starts at position 2.
                    s.cancelled = 1;
                    s.next_position = 2;
                } else {
                    // This branch is only a guard against a broken test setup.
                    s.issued = 2;
                    s.unfinished = 2;
                    s.last_issued = 1;
                    s.next_position = 2;
                    s.positions.push_back(1);
                }
                s.stopped = true;
                s.cv.notify_all();

                // The already issued panel must reach real completion before
                // the lease can be released. No await_compute_slot inside it.
                s.cv.wait(lock, [&] { return s.panel_complete; });
                s.completed += s.unfinished;
                s.unfinished = 0;
                panel_finished.store(true, std::memory_order_release);
            }
        }
        // The cache critical section is gone, but the lease is still held.
        cache_exited.store(true, std::memory_order_release);
    }

    {
        std::unique_lock<std::mutex> lock(s.mutex);
        s.first_batch_done = true;
        s.cv.notify_all();
        s.cv.wait(lock, [&] { return s.allow_resume; });
    }

    {
        ComputeLease lease;
        {
            std::lock_guard<std::mutex> cache_lock(cache_mutex);
            std::unique_lock<std::mutex> lock(s.mutex);
            s.issued += 1;
            s.unfinished += 1;
            s.last_issued = s.next_position;
            s.positions.push_back(s.last_issued);
            s.next_position += 1;
            s.completed += s.unfinished;
            s.unfinished = 0;
            s.resumed_thread = std::this_thread::get_id();
            s.second_done = true;
            s.cv.notify_all();
        }
    }
}

}  // namespace

int main() {
    set_compute_release_hook(&model_release_hook);

    Shared s;
    std::thread worker(executor, std::ref(s));

    {
        std::unique_lock<std::mutex> lock(s.mutex);
        s.cv.wait(lock, [&] { return s.first_issued; });
        require(s.issued == 1 && s.unfinished == 1 && s.completed == 0 && s.cancelled == 0,
                "first panel was not issued alone");
    }

    // Suspend from a separate thread and without holding cache_mutex. The
    // worker's lease is still alive and position 0 is still unfinished.
    std::thread suspender([&] {
        suspend_compute(true);
        // Capture the return boundary before any wait on the test harness.
        require(hook_cache_acquired.load() && panel_finished.load() && cache_exited.load(),
                "suspend returned before the release hook or drain");
        std::lock_guard<std::mutex> lock(s.mutex);
        s.acknowledged = true;
        s.cv.notify_all();
    });

    while (!compute_suspended()) std::this_thread::yield();

    {
        std::unique_lock<std::mutex> lock(s.mutex);
        require(!hook_entered.load(), "release hook entered with a panel outstanding");
        require(!s.acknowledged, "yield was acknowledged before the panel finished");
        require(s.unfinished == 1 && s.completed == 0, "the issued panel was not outstanding");

        s.may_check = true;
        s.cv.notify_all();
        s.cv.wait(lock, [&] { return s.stopped; });
        require(s.issued == 1 && s.unfinished == 1 && s.cancelled == 1 && s.completed == 0,
                "yield did not stop new issuance or lost a position");
        std::cout << "revoked submitted=" << s.issued << " unfinished=" << s.unfinished
                  << " cancelled=" << s.cancelled << " completed=" << s.completed << '\n';

        // The controller now releases the asynchronous panel. Completion is
        // a real event for this model; it is not a time-based guess.
        s.panel_complete = true;
        s.cv.notify_all();
        s.cv.wait(lock, [&] { return s.first_batch_done; });
    }

    suspender.join();
    {
        std::unique_lock<std::mutex> lock(s.mutex);
        require(s.acknowledged, "yield was not acknowledged after the lease drained");
        require(s.issued == 1 && s.unfinished == 0 && s.completed == 1 && s.cancelled == 1,
                "drained position accounting is wrong");
        require(s.next_position == 2, "cancelled position was not consumed");
    }
    require(hook_entered.load(), "release hook did not run");
    require(hook_cache_acquired.load(), "cache was not available in the release hook");
    require(hook_saw_panel_finished.load(), "release hook ran before panel completion");
    require(hook_saw_cache_exited.load(), "release hook ran inside the cache critical section");
    require(cache_exited.load(), "cache critical section was not exited before the lease ended");

    std::cout << "acknowledged submitted=1 unfinished=0 cancelled=1 completed=1 hook=1 "
                 "cache_exited=1\n";

    // Resume the same live executor. Its next panel is position 2; neither
    // the completed nor the cancelled position is reused.
    resume_compute();
    require(!compute_suspended(), "resume did not clear the suspended state");
    {
        std::unique_lock<std::mutex> lock(s.mutex);
        s.allow_resume = true;
        s.cv.notify_all();
    }
    {
        std::unique_lock<std::mutex> lock(s.mutex);
        s.cv.wait(lock, [&] { return s.second_done; });
        require(s.issued == 2 && s.unfinished == 0 && s.completed == 2 && s.cancelled == 1,
                "resume accounting is wrong");
        require(s.last_issued == 2 && s.next_position == 3,
                "resume reused a position or skipped one");
        require(s.positions == std::vector<int>({0, 2}), "issued position history is wrong");
        require(s.executor_thread == s.resumed_thread, "executor was recreated");
    }

    worker.join();
    set_compute_release_hook(nullptr);
    std::cout << "resumed submitted=2 unfinished=0 cancelled=1 completed=2 "
                 "last_position=2 next_position=3 same_thread=1\n";
    return 0;
}
