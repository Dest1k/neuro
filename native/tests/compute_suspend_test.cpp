// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"
#include "fixtures/proof_golden.hpp"

#include <atomic>
#include <chrono>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>

namespace {
using namespace neuro::host;

int checks = 0;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

struct ResumeOnExit {
    ~ResumeOnExit() { resume_compute(); }
};

void wait_until(const std::atomic<int>& flag) {
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (flag.load() == 0) {
        if (std::chrono::steady_clock::now() > deadline)
            throw std::runtime_error("worker did not reach the suspend point");
        std::this_thread::yield();
    }
}

struct HookCounter {
    static std::atomic<int>* slot;
    static void run() noexcept {
        if (slot) slot->fetch_add(1);
    }
};
std::atomic<int>* HookCounter::slot = nullptr;

void lease_blocks_until_resume() {
    suspend_compute();
    std::atomic<int> started{0};
    std::atomic<int> entered{0};
    std::string error;
    std::thread worker([&] {
        try {
            started.store(1);
            ComputeLease lease;
            entered.store(1);
        } catch (const std::exception& failure) {
            error = failure.what();
        }
    });
    wait_until(started);
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    require(entered.load() == 0, "ComputeLease entered while compute was suspended");
    resume_compute();
    worker.join();
    require(error.empty(), "ComputeLease worker failed");
    require(entered.load() == 1, "ComputeLease did not enter after resume");
}

void hook_waits_for_the_open_lease() {
    std::atomic<int> hooks{0};
    HookCounter::slot = &hooks;
    set_compute_release_hook(&HookCounter::run);
    std::atomic<int> done{0};
    std::thread stopper;
    {
        ComputeLease lease;
        stopper = std::thread([&] {
            suspend_compute();
            done.store(1);
        });
        std::this_thread::sleep_for(std::chrono::milliseconds(200));
        ComputeLease nested(true);
        require(bool(nested), "admitted CUDA call must not deadlock behind suspend");
        require(done.load() == 0, "suspend returned while a lease was open");
        require(hooks.load() == 0, "release hook ran while a lease was open");
    }
    stopper.join();
    ComputeLease blocked(true);
    require(!blocked, "new engine attempt entered during pause");
    require(done.load() == 1, "suspend did not finish after the lease");
    require(hooks.load() == 1, "release hook did not run after the lease");
    resume_compute();
    set_compute_release_hook(nullptr);
    ComputeLease after;
    require(!compute_suspended(), "resume left compute suspended");
}

// The controller can request memory later without first admitting a worker.
// Use a separate thread for the live lease. A try-only lease on that thread
// is nested, whereas the controller's try-only probes must be denied.
void retain_then_release() {
    std::atomic<int> hooks{0}, active{0};
    std::atomic<bool> completed{false};
    HookCounter::slot = &hooks;
    set_compute_release_hook(&HookCounter::run);

    std::thread worker([&] {
        ComputeLease lease;
        active.store(1);
        while (!compute_suspended()) std::this_thread::yield();
        ComputeLease nested(true);
        completed.store(bool(nested));
    });
    wait_until(active);
    suspend_compute(false);
    const bool drained = completed.load();
    worker.join();
    const bool kept = compute_suspended() && !ComputeLease(true) && hooks.load() == 0;
    suspend_compute(true);
    const bool released = compute_suspended() && !ComputeLease(true) && hooks.load() == 1;
    suspend_compute(false);
    const bool still_closed = compute_suspended() && !ComputeLease(true) && hooks.load() == 1;
    resume_compute();
    const bool admitted = !compute_suspended() && bool(ComputeLease(true)) && hooks.load() == 1;
    set_compute_release_hook(nullptr);
    HookCounter::slot = nullptr;

    require(drained, "retain did not drain admitted nested work");
    require(kept, "retain released memory or admitted new work");
    require(released, "escalation must release exactly once without admission");
    require(still_closed, "a later retain changed the closed state");
    require(admitted, "resume did not restore admission or repeated release");
}

Job fixture_job() {
    Job job;
    job.job_id = "suspend-job";
    job.header = neuro::pearl_golden::fixed_header;
    job.target = neuro::proof_golden::pool_target_be;
    job.cert_version = 3;
    job.shape = {128, 128};
    job.connection = 1;
    return job;
}

void coordinator_does_not_start_compute_while_suspended() {
    Coordinator coordinator;
    const auto ticket = coordinator.publish(fixture_job());
    suspend_compute();
    std::atomic<int> started{0};
    std::atomic<int> entered{0};
    std::string error;
    std::thread worker([&] {
        try {
            started.store(1);
            (void)coordinator.run_one(ticket, neuro::pearl_golden::fixed_seed,
                                      [&](const neuro::fullk::Input&) {
                                          entered.store(1);
                                          return neuro::fullk::Result{};
                                      });
        } catch (const std::exception& failure) {
            error = failure.what();
        }
    });
    wait_until(started);
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    require(entered.load() == 0, "attempt compute ran while suspended");
    resume_compute();
    worker.join();
    require(error.empty(), "suspended attempt worker failed");
    require(entered.load() == 1, "attempt compute did not run after resume");
    require(coordinator.current(ticket), "suspend replaced the job generation");
}

}  // namespace

int main() {
    ResumeOnExit guard;
    try {
        require(!compute_suspended(), "compute starts suspended");
        lease_blocks_until_resume();
        hook_waits_for_the_open_lease();
        retain_then_release();
        coordinator_does_not_start_compute_while_suspended();
        require(!compute_suspended(), "test left compute suspended");
        std::cout << "{\"schema\":\"neuro.compute_suspend_test.v1\",\"status\":\"PASS\","
                     "\"checks\":" << checks
                  << ",\"gpu_execution_observed\":false,\"live_pool\":false}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
