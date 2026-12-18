// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <exception>
#include <future>
#include <iostream>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {
using namespace neuro;
using namespace neuro::host;
using namespace std::chrono_literals;

std::atomic<std::size_t> checks{0};
int handoffs = 0;
int cancelled_results = 0;
int backend_errors = 0;
int computed_misses = 0;
int attempts = 0;
int rejected_retries = 0;
int held_tails = 0;
std::vector<std::string> records;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    checks.fetch_add(1);
}

class Gate {
public:
    void wait() {
        std::unique_lock<std::mutex> lock(mutex_);
        if (!cv_.wait_for(lock, 10s, [&] { return open_; }))
            throw std::runtime_error("compute barrier timed out");
    }

    void release() {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            open_ = true;
        }
        cv_.notify_all();
    }

private:
    std::mutex mutex_;
    std::condition_variable cv_;
    bool open_ = false;
};

// Last local destroyed both on return and when the backend throws.
struct CallbackExit {
    std::atomic<bool>& flag;
    ~CallbackExit() { flag.store(true); }
};

struct HookProbe {
    std::atomic<int> calls{0};
    std::atomic<bool> before_callback_exit{false};
    std::atomic<bool> wrong_thread{false};
    std::atomic<bool> callback_exited{false};
};

thread_local bool on_stopper = false;
HookProbe* active_hook = nullptr;

void release_hook() noexcept {
    if (!active_hook) return;
    if (!active_hook->callback_exited.load()) active_hook->before_callback_exit.store(true);
    if (!on_stopper) active_hook->wrong_thread.store(true);
    ++active_hook->calls;
}

// Install before starting the threads. Unregister only after the futures join.
struct HookScope {
    explicit HookScope(HookProbe& probe) {
        active_hook = &probe;
        set_compute_release_hook(&release_hook);
    }
    ~HookScope() {
        set_compute_release_hook(nullptr);
        active_hook = nullptr;
        if (compute_suspended()) resume_compute();
    }
};

// Declare after futures, so an assertion failure unblocks their threads first.
struct UnblockOnFailure {
    Gate& gate;
    Gate* exit_gate = nullptr;
    ~UnblockOnFailure() {
        if (std::uncaught_exceptions()) {
            gate.release();
            if (exit_gate) exit_gate->release();
            resume_compute();
        }
    }
};

void stop_and_check(const HookProbe& hook, bool release) {
    on_stopper = true;
    suspend_compute(release);
    const bool exited = hook.callback_exited.load();
    const int count = hook.calls.load();
    on_stopper = false;
    require(exited, "suspend returned before callback exit");
    require(count == (release ? 1 : 0) && !hook.before_callback_exit.load() &&
            !hook.wrong_thread.load(), "release hook timing, thread or count differs");
}

Job make_job(int cols) {
    const auto& fixture = pearl_golden::fixtures.back();
    Job job;
    job.job_id = "offline-geo1-lease-v3";
    job.header = fixture.header;
    job.target[2] = 0x08;
    job.cert_version = fixture.cert_version;
    job.shape = {1536, cols};
    job.connection = 1;
    return job;
}

fullk::Result synthetic_miss() {
    fullk::Result result;
    result.jackpot_evaluated = true;
    result.jackpot_hit = false;
    return result;
}

void wait_for_suspension() {
    const auto deadline = std::chrono::steady_clock::now() + 10s;
    while (!compute_suspended()) {
        if (std::chrono::steady_clock::now() >= deadline)
            throw std::runtime_error("suspend_compute did not assert HOLD");
        std::this_thread::yield();
    }
}

template<typename T>
void await(std::future<T>& future, const std::string& message) {
    require(future.wait_for(10s) == std::future_status::ready, message);
}

void check_result(Coordinator& coordinator, const std::string& label, const Result& result,
                  const Ticket& ticket, std::uint32_t index, Status expected,
                  const std::string& expected_error = {}) {
    ++attempts;
    require(result.status == expected,
            label + ": expected " + status_name(expected) + ", got " +
            status_name(result.status) + ": " + result.error);
    require(result.ticket.job == ticket.job && result.ticket.generation == ticket.generation,
            label + ": result changed the job identity");
    require(result.ticket.attempt && result.ticket.attempt->root_seed == pearl_golden::fixed_seed &&
            result.ticket.attempt->index == index, label + ": result changed the attempt identity");
    require(!result.share, label + ": result contained a share");
    require(!coordinator.commit(result, [&](const Share&) { ++handoffs; return true; }),
            label + ": result reached the handoff sink");
    if (expected == Status::error) {
        require(result.error == expected_error && result.tiles_scanned == 0,
                label + ": original backend error was not preserved");
        ++backend_errors;
    } else {
        require(result.error.empty(), label + ": unexpected result error");
        if (expected == Status::cancelled) {
            require(result.tiles_scanned == 0, label + ": cancellation counted tiles");
            ++cancelled_results;
        } else {
            require(expected == Status::miss && result.tiles_scanned ==
                    (ticket.job->shape.cols == 5120 ? 61440u : 72192u),
                    label + ": computed miss has the wrong tile count");
            ++computed_misses;
        }
    }
}

struct BlockedResult {
    Result result;
    std::vector<Stage> stages;
    int admissions = 0;
    int computes = 0;
};

BlockedResult try_index_zero(Coordinator& coordinator, const Ticket& ticket) {
    BlockedResult observed;
    observed.result = coordinator.run_attempt(ticket, pearl_golden::fixed_seed, 0,
        [&](const fullk::Input&) {
            ++observed.computes;
            return synthetic_miss();
        }, [&](Stage stage, const Ticket&) {
            observed.stages.push_back(stage);
        }, true, [&] {
            ++observed.admissions;
            return true;
        });
    return observed;
}

Result run_permitted(Coordinator& coordinator, const Ticket& ticket, std::uint32_t index,
                     int& admissions, int& computes) {
    Ticket bound;
    return coordinator.run_attempt(ticket, pearl_golden::fixed_seed, index,
        [&](const fullk::Input& input) {
            ++computes;
            require(computes == 1 && admissions == 1, "permitted compute was not single-shot");
            require(bound.attempt && bound.attempt->index == index && coordinator.current(bound),
                    "permitted compute lost its current bound ticket");
            require(input.shape.rows == ticket.job->shape.rows &&
                    input.shape.cols == ticket.job->shape.cols && input.signal_attempt == index,
                    "permitted compute received the wrong shape or index");
            return synthetic_miss();
        }, [&](Stage stage, const Ticket& observed) {
            if (stage == Stage::before_compute) bound = observed;
        }, true, [&] {
            ++admissions;
            return true;
        });
}

void run_scenario(int old_cols, int new_cols, bool backend_failure, bool release,
                  bool replace_first) {
    const auto label = std::to_string(old_cols) + "-" + std::to_string(new_cols) +
                       (backend_failure ? "-error" : "-stale-miss") +
                       (replace_first ? "-replace-first" : "-hold-first") +
                       (release ? "-release" : "-retain");
    require(!compute_suspended(), label + ": scenario started under HOLD");
    Coordinator coordinator;
    const auto old_job = make_job(old_cols);
    const auto new_job = make_job(new_cols);
    const auto old_ticket = coordinator.publish(old_job);
    Gate gate;
    HookProbe hook;
    HookScope hook_scope(hook);

    Gate exit_gate;
    std::promise<bool> nested_finished;
    auto nested_future = nested_finished.get_future();
    std::promise<void> entered;
    auto entered_future = entered.get_future();
    std::atomic<int> old_admissions{0};
    std::atomic<int> old_computes{0};
    Ticket old_bound;
    std::future<Result> worker;
    std::future<void> stopper;
    std::future<bool> blocked_lease;
    UnblockOnFailure unwind{gate, &exit_gate};
    worker = std::async(std::launch::async, [&] {
        return coordinator.run_attempt(old_ticket, pearl_golden::fixed_seed, 0,
            [&](const fullk::Input& input) -> fullk::Result {
                CallbackExit mark{hook.callback_exited};
                ++old_computes;
                require(old_computes == 1 && old_admissions == 1,
                        label + ": active callback did not have exactly one admission");
                require(old_bound.attempt && old_bound.attempt->index == 0 &&
                        coordinator.current(old_bound), label + ": callback started stale");
                require(input.shape.rows == old_job.shape.rows && input.shape.cols == old_job.shape.cols &&
                        input.signal_attempt == 0, label + ": active callback received wrong input");
                entered.set_value();
                gate.wait();
                require(coordinator.cancelled(old_bound) && compute_suspended(),
                        label + ": callback resumed without both HOLD and replacement");
                bool admitted;
                {
                    ComputeLease nested(true);
                    admitted = bool(nested);
                }
                nested_finished.set_value(admitted);
                exit_gate.wait();
                if (backend_failure)
                    throw std::runtime_error("injected backend failure after HOLD and replacement");
                return synthetic_miss();
            }, [&](Stage stage, const Ticket& observed) {
                if (stage == Stage::before_compute) old_bound = observed;
            }, true, [&] {
                ++old_admissions;
                return true;
            });
    });

    await(entered_future, label + ": active callback did not arrive");
    Ticket new_ticket;
    if (replace_first) {
        new_ticket = coordinator.publish(new_job);
        require(!compute_suspended(), label + ": HOLD preceded the requested replacement");
    }
    stopper = std::async(std::launch::async, [&] { stop_and_check(hook, release); });
    wait_for_suspension();
    require(!hook.callback_exited.load(), label + ": callback exited before its barrier opened");
    require(stopper.wait_for(0s) == std::future_status::timeout,
            label + ": suspend returned before the active callback exited");
    require(hook.calls.load() == 0, label + ": release hook ran before the active callback exited");

    if (!replace_first) {
        require(coordinator.current(old_ticket), label + ": job lost before replacement");
        new_ticket = coordinator.publish(new_job);
    }
    require(coordinator.cancelled(old_ticket) && coordinator.current(new_ticket),
            label + ": replacement did not retire the old generation");
    gate.release();
    await(nested_future, label + ": nested lease did not finish");
    require(nested_future.get(), label + ": in-flight thread lost its nested lease");
    // Make the independent probe while the outer callback is still held
    // but its nested lease has already been destroyed.
    blocked_lease = std::async(std::launch::async, [] {
        ComputeLease lease(true);
        return static_cast<bool>(lease);
    });
    await(blocked_lease, label + ": independent lease probe hung");
    require(!blocked_lease.get(), label + ": independent lease entered during HOLD");
    require(!hook.callback_exited.load() && stopper.wait_for(0s) == std::future_status::timeout &&
            hook.calls.load() == 0, label + ": release overtook the held callback");

    exit_gate.release();
    await(stopper, label + ": suspend did not finish after callback exit");
    stopper.get();
    await(worker, label + ": active worker did not finish");
    const auto old_result = worker.get();
    require(hook.callback_exited.load(), label + ": callback exit was not observed");
    require(hook.calls.load() == (release ? 1 : 0) && !hook.before_callback_exit.load(),
            label + ": release hook count or ordering differs");
    require(compute_suspended(), label + ": HOLD did not remain asserted before resume");
    if (backend_failure) {
        check_result(coordinator, label + "-active", old_result, old_ticket, 0, Status::error,
                     "arithmetic backend failed: injected backend failure after HOLD and replacement");
    } else {
        check_result(coordinator, label + "-active", old_result, old_ticket, 0, Status::cancelled);
    }
    require(old_admissions == 1 && old_computes == 1,
            label + ": active callback admission or compute count differs");

    const auto blocked_ticket = coordinator.publish(new_job);
    require(blocked_ticket.generation == new_ticket.generation && blocked_ticket.job == new_ticket.job,
            label + ": duplicate new job reset its attempt plan");
    auto blocked = try_index_zero(coordinator, blocked_ticket);
    require(blocked.stages == std::vector<Stage>{Stage::before_prepare, Stage::after_prepare,
                                                Stage::before_compute},
            label + ": expected completed preparation and no after_compute");
    check_result(coordinator, label + "-blocked", blocked.result, blocked_ticket, 0, Status::cancelled);
    require(blocked.admissions == 0 && blocked.computes == 0 && coordinator.current(blocked_ticket),
            label + ": suspended new attempt reached admission or compute");

    resume_compute();
    require(!compute_suspended(), label + ": resume left HOLD asserted");
    const auto duplicate = try_index_zero(coordinator, blocked_ticket);
    require(duplicate.stages.empty() && !duplicate.admissions && !duplicate.computes &&
            duplicate.result.status == Status::error && !duplicate.result.ticket.attempt &&
            duplicate.result.ticket.job == blocked_ticket.job &&
            duplicate.result.ticket.generation == blocked_ticket.generation &&
            duplicate.result.error.find("single-use") != std::string::npos &&
            !duplicate.result.share && duplicate.result.tiles_scanned == 0,
            label + ": the consumed index was reusable after resume");
    ++rejected_retries;
    int retry_admissions = 0;
    int retry_computes = 0;
    const auto retry = run_permitted(coordinator, blocked_ticket, 1, retry_admissions, retry_computes);
    check_result(coordinator, label + "-retry", retry, blocked_ticket, 1, Status::miss);
    require(retry_admissions == 1 && retry_computes == 1,
            label + ": first permitted new-form call count differs");
    require(hook.calls.load() == (release ? 1 : 0) && !hook.before_callback_exit.load(),
            label + ": later work changed the release observation");
    std::ostringstream out;
    out << "{\"case\":\"" << label << "\",\"release\":" << (release ? "true" : "false")
        << ",\"replace_first\":" << (replace_first ? "true" : "false")
        << ",\"active_status\":\"" << status_name(old_result.status)
        << "\",\"active_compute\":" << old_computes.load()
        << ",\"blocked_status\":\"" << status_name(blocked.result.status)
        << "\",\"blocked_admissions\":" << blocked.admissions
        << ",\"blocked_compute\":" << blocked.computes
        << ",\"retry_status\":\"" << status_name(retry.status)
        << "\",\"retry_index\":1,\"release_hooks\":" << hook.calls.load()
        << ",\"hook_before_callback_exit\":" << (hook.before_callback_exit.load() ? "true" : "false")
        << '}';
    records.push_back(out.str());
}

// Keep the generation current so that the real after_compute checkpoint
// runs. Stop while that checkpoint is still blocked, without creating a hit.
void hold_during_host_tail(int cols, bool release) {
    const auto label = std::to_string(cols) + "-host-tail";
    require(!compute_suspended(), label + ": unexpected HOLD");
    Coordinator coordinator;
    const auto ticket = coordinator.publish(make_job(cols));
    HookProbe hook;
    HookScope hook_scope(hook);
    Gate gate;
    std::promise<void> reached;
    auto entered = reached.get_future();
    std::future<Result> worker;
    std::future<void> stopper;
    UnblockOnFailure unwind{gate};
    worker = std::async(std::launch::async, [&] {
        return coordinator.run_attempt(ticket, pearl_golden::fixed_seed, 0,
            [&](const fullk::Input&) {
                CallbackExit mark{hook.callback_exited};
                return synthetic_miss();
            }, [&](Stage stage, const Ticket&) {
                if (stage == Stage::after_compute) {
                    reached.set_value();
                    gate.wait();
                }
            }, true, [] { return true; });
    });
    await(entered, label + ": after_compute not reached");
    entered.get();
    stopper = std::async(std::launch::async, [&] { stop_and_check(hook, release); });
    require(stopper.wait_for(3s) == std::future_status::ready,
            label + ": suspend waited on the host checkpoint");
    stopper.get();
    require(compute_suspended() && worker.wait_for(0s) == std::future_status::timeout,
            label + ": worker did not stay at after_compute through suspension");
    gate.release();
    await(worker, label + ": host checkpoint did not finish");
    check_result(coordinator, label, worker.get(), ticket, 0, Status::miss);
    require(compute_suspended(), label + ": worker cleared HOLD");
    resume_compute();
    ++held_tails;
}

} // namespace

int main() {
    try {
        require(pearl_golden::fixtures.back().cert_version == 3, "fixture is not synthetic v3");
        for (const int cols : {5120, 6016}) {
            for (const bool release : {false, true}) {
                for (const bool replace_first : {false, true})
                    for (const bool failure : {false, true})
                        run_scenario(cols, cols == 5120 ? 6016 : 5120,
                                     failure, release, replace_first);
                hold_during_host_tail(cols, release);
            }
        }
        require(records.size() == 16 && attempts == 52 && cancelled_results == 24 &&
                backend_errors == 8 && computed_misses == 20 && handoffs == 0 &&
                rejected_retries == 16 && held_tails == 4,
                "scenario totals or zero-handoff contract differ");
        require(!compute_suspended(), "test left compute suspended");
        std::cout << "{\"schema\":\"neuro.geo1_lease.v1\",\"status\":\"pass\",\"checks\":"
                  << checks.load() << ",\"scenarios\":" << records.size() << ",\"attempts\":"
                  << attempts << ",\"cancelled\":" << cancelled_results << ",\"backend_errors\":"
                  << backend_errors << ",\"computed_misses\":" << computed_misses
                  << ",\"rejected_retries\":" << rejected_retries
                  << ",\"host_tail_controls\":" << held_tails
                  << ",\"handoffs\":" << handoffs << ",\"cases\":[";
        for (std::size_t i = 0; i < records.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << records[i];
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_lease: " << error.what() << '\n';
        return 1;
    }
}
