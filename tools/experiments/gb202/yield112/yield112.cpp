// SPDX-License-Identifier: MIT
// YIELD112. Use the actual host admission, cancellation and position ledger.
// Only the GPU scan, the stream completion and the cache are simulated.
#include "neuro/compute_suspend.hpp"
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"
#include "fixtures/proof_golden.hpp"
#include <atomic>
#include <cstdlib>
#include <iostream>
#include <mutex>
#include <thread>
#include <vector>

using namespace neuro;
using namespace neuro::host;

namespace {
std::mutex cache;
std::atomic<bool> drained{false}, left_cache{false}, released{false}, ack{false};

void check(bool ok, const char* message) {
    if (!ok) {
        std::cerr << "yield112 failed: " << message << std::endl;
        std::_Exit(EXIT_FAILURE);
    }
}

void release_hook() noexcept {
    // Observe entry before contending for the cache. A lock could hide early release.
    check(drained && left_cache, "release hook preceded drain or cache exit");
    std::lock_guard<std::mutex> lock(cache);
    check(!released.exchange(true), "duplicate release hook");
}

void suspend() {
    suspend_compute(true);
    check(released && left_cache && drained, "early suspend acknowledgement");
    ack = true;
}

fullk::Result unexpected_replay(const fullk::Input&) {
    check(false, "unexpected replay");
    return {};
}
}  // namespace

int main() {
    const auto& fixture = pearl_golden::fixtures[1];
    Job job;
    job.job_id = "offline-yield112";
    job.header = fixture.header;
    job.target = proof_golden::pool_target_be;
    job.cert_version = fixture.cert_version;
    job.shape = fixture.shape;
    job.connection = 1;
    const auto seed = pearl_golden::fixed_seed;
    Coordinator coordinator;
    const auto ticket = coordinator.publish(job);
    const auto worker = std::this_thread::get_id();
    set_compute_release_hook(&release_hook);
    std::thread controller;
    int submitted = 0, completed = 0;
    const auto allowed = [] { return true; };  // Only suspend stops the producer.
    auto scan = [&](std::uint32_t count, const NextPanel& next) {
        // scan_cuda_batch takes a nested lease and then the cache mutex.
        ComputeLease nested;
        {
            std::lock_guard<std::mutex> lock(cache);
            check(count == 2 && next(), "missing first panel");
            ++submitted;
            controller = std::thread(suspend);
            while (!compute_suspended()) std::this_thread::yield();
            check(!next(), "producer offered a second panel after suspension");
            check(!ack && !released && submitted - completed == 1, "premature acknowledgement");
            std::cout << "revoked submitted=1 unfinished=1 ack=0\n";
            ++completed;  // completion of the simulated stream
            drained = true;
        }
        left_cache = true;
        check(!ack && !released, "release inside the nested lease");
        return std::vector<int>{-1};
    };
    const auto first = coordinator.run_batch(ticket, seed, 0, 2, scan, unexpected_replay, allowed);
    check(controller.joinable(), "scanner not reached");
    controller.join();
    check(ack && released && compute_suspended(), "missing acknowledgement");
    check(first.size() == 2 && first[0].status == Status::miss && first[0].tiles_scanned > 0 &&
          first[1].status == Status::cancelled && first[1].tiles_scanned == 0, "wrong ledger");
    check(!ComputeLease(true), "new lease admitted while suspended");
    std::cout << "drained completed=1 cancelled=1 hook=1 ack=1\n";
    resume_compute();
    check(!compute_suspended(), "resume failed");
    const auto retry = coordinator.run_attempt(ticket, seed, 1, unexpected_replay);
    check(retry.status == Status::error && retry.error.find("consecutive") != std::string::npos,
          "cancelled position reused");
    const auto second = coordinator.run_batch(ticket, seed, 2, 1,
        [&](std::uint32_t count, const NextPanel& next) {
            check(std::this_thread::get_id() == worker && count == 1 && next(), "resume failed");
            ++submitted;
            ++completed;
            return std::vector<int>{-1};
        }, unexpected_replay, allowed);
    check(second.size() == 1 && second[0].status == Status::miss &&
          submitted == 2 && completed == 2, "wrong resumed position accounting");
    set_compute_release_hook(nullptr);
    std::cout << "resumed position=2 index_1_rejected same_worker=1 submitted=2 completed=2\n";
}
