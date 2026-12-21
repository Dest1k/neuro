// SPDX-License-Identifier: MIT
// One synthetic pair, no pool, model, proof submission or inference control RPC.
#include "../yield16/guard.hpp"
#include "timing.hpp"
#include "neuro/compute_suspend.hpp"
#include "neuro/miner_ledger.hpp"
#include <atomic>
#include <chrono>
#include <filesystem>
#include <iostream>
#include <string>
#include <thread>
#include <sys/stat.h>
#include <unistd.h>

namespace y16 {
namespace fs = std::filesystem;
constexpr unsigned width = 2, boundary = 16, limit = 64;
constexpr char scope[] = "offline-buffer17";
constexpr auto shape = neuro::fullk::Shape{1536, 5120};
static_assert(width <= batch_capacity(shape) && limit == neuro::pearl::max_attempts);
constexpr std::size_t tiles = 61440;

struct Trace {
    Tick begin{}, signal{}, dispatch{}, visible{}, query{}, refused{}, drained{}, ack{};
    Tick settled{}, sampled{}, resume{}, resumed{}, first{}, first_settled{}, end{};
    Tick cancel_start{}, cancel_end{}, claim_start{}, claim_end{};
    Tick reserve18_start{}, reserve18_end{}, reserve19_start{}, reserve19_end{};
    Tick prepare18_start{}, prepare18_end{}, prepare19_start{}, prepare19_end{};
    Tick scan_start{}, scan_end{}, finish_start{};
    Allocations allocations;
    Snapshot before{}, held{}, after{};
    unsigned issued{}, delivered{}, cancelled{}, blocked{};
    bool pending{};
};

// Once the request is visible, the scanner may finish and leave both leases.
// It must never wait for the suspension acknowledgement under the cache lock.
struct Control {
    Trace& trace;
    const bool release;
    std::atomic<bool> armed{false}, request{false}, abort{false}, failed{false};
    std::thread thread;
    Control(Trace& t, bool drop) : trace(t), release(drop) {}
    void prepare() {
        thread = std::thread([this] {
            armed = true;
            while (!request) {
                if (abort) return;
                std::this_thread::yield();
            }
            try {
                trace.dispatch = now();
                suspend_compute(release);
                if (release) check_release();
                else check_kept();
                trace.ack = now();
            } catch (...) { failed = true; }
        });
        while (!armed) std::this_thread::yield();
    }
    void interrupt() {
        require(armed && !request, "duplicate signal");
        trace.signal = now();
        request = true;
        while (!compute_suspended()) {
            require(!failed && now() - trace.signal < 100000000, "suspension timeout");
            std::this_thread::yield();
        }
        trace.visible = now();
        require(trace.visible - trace.signal < 100000000, "late signal");
        trace.pending = outstanding();
        trace.query = now();
    }
    void finish() {
        require(request, "missing signal");
        thread.join();
        require(!failed && compute_suspended() && !ComputeLease(true), "suspension not held");
        require(trace.signal <= trace.dispatch && trace.dispatch <= trace.visible &&
                trace.visible <= trace.query && trace.query <= trace.refused &&
                trace.refused <= trace.drained && trace.drained <= trace.ack,
                "invalid suspension order");
    }
    ~Control() {
        abort = true;
        if (thread.joinable()) thread.join();
    }
};

void inspect(const Snapshot& s, const Snapshot& base, bool full) {
    require(s.resident == full && s.context == base.context && s.stream == base.stream,
            "buffer, context or stream discontinuity");
    require(s.total_bytes == base.total_bytes && s.free_bytes >= (2048ULL << 20) &&
            s.free_bytes <= s.total_bytes, "invalid memory state");
}

Trace arm(const Worker& worker, const fs::path& path, const Job& job, const MinerPlan& initial, bool release) {
    Trace t;
    Control ctrl(t, release);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(job);
    MinerLedger ledger(path, scope);
    require(!compute_suspended() && ledger.connection() == job.connection,
            "unexpected initial state");
    for (unsigned base = 0; base < limit; base += width) {
        worker.check();
        const bool resumed_pair = base == boundary + width;
        if (resumed_pair) {
            t.resume = now();
            resume_compute();
            t.resumed = now();
            require(!compute_suspended(), "failed resume");
        }
        if (resumed_pair) t.claim_start = now();
        const auto plan = ledger.claim(job, true, false);
        if (resumed_pair) t.claim_end = now();
        require(plan.seed == initial.seed && plan.series == initial.series &&
                plan.index == base, "different work or reused position");
        const bool at_boundary = base == boundary;
        if (at_boundary) {
            t.before = snapshot();
            inspect(t.before, t.before, true);
            ctrl.prepare();
            t.begin = now();
        }
        for (unsigned slot = 0; slot < width; ++slot) {
            if (resumed_pair) (slot ? t.reserve19_start : t.reserve18_start) = now();
            ledger.reserve_attempt(plan.series, base + slot, true);
            if (resumed_pair) (slot ? t.reserve19_end : t.reserve18_end) = now();
        }

        unsigned pulled = 0, delivered = 0;
        const auto run = [&](std::uint32_t count, const NextPanel& next) {
            require(count == width, "width changed");
            const NextPanel source = [&]() -> const neuro::fullk::Input* {
                if (at_boundary && pulled == 1) ctrl.interrupt();
                // Exact producer, including both permission checks around prepare.
                if (resumed_pair) (pulled ? t.prepare19_start : t.prepare18_start) = now();
                const auto* panel = next();
                if (resumed_pair) (pulled ? t.prepare19_end : t.prepare18_end) = now();
                if (at_boundary && pulled == 1) {
                    require(!panel, "new work issued after suspension");
                    ++t.blocked;
                    t.refused = now();
                    return nullptr;
                }
                require(panel && panel->signal_attempt == base + pulled &&
                        panel->device_fuse_a && panel->device_jackpot &&
                        !panel->signal_rows.empty(), "wrong panel");
                ++pulled;
                ++t.issued;
                return panel;
            };
            auto hits = [&] {
                if (!resumed_pair) return scan(count, source);
                MeasureAllocations scope(t.allocations);
                t.scan_start = now();
                auto result = scan(count, source);
                t.scan_end = now();
                return result;
            }();
            // The scanner has synchronized its own stream, copied the results
            // and released its lock. The outer lease still protects us.
            if (at_boundary) t.drained = now();
            require(hits.size() == pulled, "incomplete device result");
            return hits;
        };

        const auto ready = [&](const Result& r) {
            const bool first = base == boundary + width && !delivered;
            if (first) t.first = now();
            require(r.ticket.attempt && r.ticket.attempt->index == base + delivered &&
                    r.ticket.attempt->root_seed == initial.seed &&
                    r.status == Status::miss && r.tiles_scanned == tiles && !r.share,
                    "invalid completed prefix");
            if (first) t.finish_start = now();
            ledger.finish(plan.series, base + delivered, AttemptOutcome::miss);
            if (first) t.first_settled = now();
            ++delivered;
            ++t.delivered;
        };
        auto results = coordinator.run_batch(ticket, plan.seed, base, width, run,
            [](const neuro::fullk::Input&) -> neuro::fullk::Result {
                throw std::runtime_error("hit outside synthetic miss protocol");
            }, [&] { worker.check(); return true; }, ready);
        if (!results.empty() && results.front().status == Status::error)
            throw std::runtime_error(results.front().error);
        require(results.size() == width && pulled == width - unsigned(at_boundary) &&
                delivered == pulled, "unsettled scan");
        for (unsigned slot = 0; slot < width; ++slot) {
            const auto& r = results[slot];
            require(r.ticket.attempt && r.ticket.attempt->index == base + slot &&
                    r.ticket.attempt->root_seed == initial.seed &&
                    r.ticket.generation == ticket.generation && r.ticket.job == ticket.job &&
                    !r.share && r.error.empty(), "invalid attempt identity");
            if (slot < delivered) {
                require(r.status == Status::miss && r.tiles_scanned == tiles,
                        "unexpected scan result");
            } else {
                require(at_boundary && slot == 1 && r.status == Status::cancelled &&
                        !r.tiles_scanned, "wrong cancelled suffix");
                t.cancel_start = now();
                ledger.finish(plan.series, base + slot, AttemptOutcome::cancelled);
                t.cancel_end = now();
                ++t.cancelled;
            }
        }
        if (at_boundary) {
            t.settled = now();
            ctrl.finish();
            // The request lost the race. Preserve the cancelled prefix, then
            // retire via the normal observer without starting any more work.
            if (!t.pending) {
                ledger.lose_connection(job.connection);
                require(ledger.healthy(), "checkpoint failed");
                return t;
            }
            t.held = snapshot();
            inspect(t.held, t.before, !release);
            t.sampled = now();
            if (release) require(t.held.free_bytes > t.before.free_bytes, "release not observable");
            // Both arms have the same quiet window for the external observer.
            while (now() - t.sampled < 150000000) {
                worker.check();
                std::this_thread::sleep_for(std::chrono::milliseconds(2));
            }
            require(compute_suspended() && !ComputeLease(true), "early re-entry");
        }
        if (resumed_pair) {
            require(t.allocations.device_allocs == (release ? 7u : 0u) &&
                    t.allocations.host_allocs == unsigned(release), "unexpected allocation count");
            t.after = snapshot();
            inspect(t.after, t.before, true);
        }
    }
    t.end = now();
    require(t.delivered == t.issued && t.issued + t.cancelled == limit &&
            t.cancelled == 1 && t.blocked == t.cancelled &&
            coordinator.series_complete(ticket), "incomplete series");
    require(t.begin < t.drained && t.drained <= t.settled && t.settled <= t.sampled &&
            t.ack <= t.sampled && t.sampled <= t.resume && t.resume <= t.resumed && t.resumed < t.first &&
            t.first <= t.first_settled && t.first_settled < t.end, "invalid timing");
    ledger.lose_connection(job.connection);
    require(ledger.healthy(), "checkpoint failed");
    return t;
}

void emit(const Trace& t) {
    std::cout << "{\"first_index\":" << boundary + width << ",\"reserved\":" << limit
              << ",\"issued\":" << t.issued << ",\"completed\":" << t.delivered
              << ",\"cancelled\":" << t.cancelled << ",\"blocked\":" << t.blocked
              << ",\"pending\":" << std::boolalpha << t.pending;
#define STAMP(name) std::cout << ",\"" #name "_ns\":" << t.name
    STAMP(cancel_start);
    STAMP(cancel_end);
    STAMP(claim_start);
    STAMP(claim_end);
    STAMP(reserve18_start);
    STAMP(reserve18_end);
    STAMP(reserve19_start);
    STAMP(reserve19_end);
    STAMP(prepare18_start);
    STAMP(prepare18_end);
    STAMP(prepare19_start);
    STAMP(prepare19_end);
    STAMP(scan_start);
    STAMP(scan_end);
    STAMP(finish_start);
    STAMP(begin);
    STAMP(signal);
    STAMP(dispatch);
    STAMP(visible);
    STAMP(query);
    STAMP(refused);
    STAMP(drained);
    STAMP(ack);
    STAMP(settled);
    STAMP(sampled);
    STAMP(resume);
    STAMP(resumed);
    STAMP(first);
    STAMP(first_settled);
    STAMP(end);
#undef STAMP
    const auto& a = t.allocations;
    std::cout << ",\"device_allocs\":" << a.device_allocs << ",\"host_allocs\":" << a.host_allocs
              << ",\"device_alloc_ns\":" << a.device_alloc_ns << ",\"host_alloc_ns\":" << a.host_alloc_ns
              << ",\"upload_ns\":" << a.upload_ns << ",\"upload_bytes\":" << a.upload_bytes;
    std::cout << ",\"samples\":[";
    const char* sep = "";
    for (auto s : {t.before, t.held, t.after}) {
        std::cout << sep << "{\"context\":" << s.context << ",\"stream\":" << s.stream
                  << ",\"free_bytes\":" << s.free_bytes << ",\"total_bytes\":" << s.total_bytes
                  << ",\"resident\":" << s.resident << "}";
        sep = ",";
    }
    std::cout << "]}";
}
} // namespace y16

int main(int argc, char** argv) try {
    using namespace y16;
#ifdef BUFFER17_HOST
    constexpr char mode[] = "--simulate", backend[] = "host-model";
#else
    constexpr char mode[] = "--isolated-pair", backend[] = "sm120";
#endif
    require(argc == 3 && std::string(argv[1]) == mode, "wrong mode or arguments");
    Worker worker;
    umask(0077);
    const fs::path dir(argv[2]);
    require(dir.is_absolute() && fs::create_directory(dir), "fresh scratch directory required");
    init();
    worker.active = true;
    Job job;
    job.job_id = scope;
    job.header.fill(42);
    job.target.back() = 1;
    job.shape = shape;
    MinerPlan initial;
    {
        MinerLedger seed(dir / "template", scope);
        job.connection = seed.next_connection();
        initial = seed.claim(job);
        require(initial.index == 0, "dirty seed");
        seed.lose_connection(job.connection);
        require(seed.healthy(), "template failure");
    }
    for (auto name : {"keep", "release"})
        require(fs::copy_file(dir / "template", dir / name), "cannot pair initial ledgers");
    const auto a = arm(worker, dir / "keep", job, initial, false);
    if (!a.pending) { worker.retire(); return 3; }
    const auto b = arm(worker, dir / "release", job, initial, true);
    if (!b.pending) { worker.retire(); return 3; }
    inspect(b.before, a.before, true);
    worker.retire();
    std::cout << "{\"schema\":\"neuro.buffer17.v1\",\"backend\":\"" << backend
              << "\",\"pid\":" << getpid() << ",\"width\":" << width
              << ",\"cut_index\":" << boundary << ",\"shape\":[1536,5120,4096],\"keep\":";
    emit(a);
    std::cout << ",\"release\":";
    emit(b);
    std::cout << "}" << std::endl;
    if (!std::cout) return 2;
    return 0;
} catch (const std::exception& e) {
    std::cerr << "buffer17: " << e.what() << '\n';
    return 2;
}
