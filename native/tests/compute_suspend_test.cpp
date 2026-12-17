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
