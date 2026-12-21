// SPDX-License-Identifier: MIT
// One synthetic pair, no pool, model, proof submission or inference control RPC.
#include "guard.hpp"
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
using Tick = std::uint64_t;
constexpr unsigned width = 2, boundary = 16, limit = 64;
constexpr char scope[] = "offline-yield16";
constexpr auto shape = neuro::fullk::Shape{1536, 5120};
static_assert(width <= batch_capacity(shape) && limit == neuro::pearl::max_attempts);
constexpr std::size_t tiles = 61440;

Tick now() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

struct Trace {
    Tick begin{}, signal{}, dispatch{}, visible{}, query{}, refused{}, drained{}, ack{};
    Tick settled{}, sampled{}, resume{}, resumed{}, first{}, first_settled{}, end{};
    Snapshot before{}, held{}, after{};
    unsigned issued{}, delivered{}, cancelled{}, blocked{};
    bool pending{};
};

// Once the request is visible, the scanner may finish and leave both leases.
// It must never wait for the suspension acknowledgement under the cache lock.
struct Control {
    Trace& trace;
    std::atomic<bool> armed{false}, request{false}, abort{false}, failed{false};
    std::thread thread;
    explicit Control(Trace& t) : trace(t) {}
    void prepare() {
        thread = std::thread([this] {
            armed = true;
            while (!request) {
                if (abort) return;
                std::this_thread::yield();
            }
            try {
                trace.dispatch = now();
                suspend_compute(true);
                check_release();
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

Trace arm(const Worker& worker, const fs::path& path, const Job& job, const MinerPlan& initial, bool revoke) {
    Trace t;
    Control ctrl(t);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(job);
    MinerLedger ledger(path, scope);
    require(!compute_suspended() && ledger.connection() == job.connection,
            "unexpected initial state");
    for (unsigned base = 0; base < limit; base += width) {
        worker.check();
        if (base == boundary + width) {
            t.resume = now();
            if (revoke) resume_compute();
            t.resumed = now();
            require(!compute_suspended(), "failed resume");
        }
        const auto plan = ledger.claim(job, true, false);
        require(plan.seed == initial.seed && plan.series == initial.series &&
                plan.index == base, "different work or reused position");
        const bool at_boundary = base == boundary;
        const bool cut = at_boundary && revoke;
        if (at_boundary) {
            t.before = snapshot();
            inspect(t.before, t.before, true);
            if (cut) ctrl.prepare();
            t.begin = now();
        }
        for (unsigned slot = 0; slot < width; ++slot)
            ledger.reserve_attempt(plan.series, base + slot, true);

        unsigned pulled = 0, delivered = 0;
        const auto run = [&](std::uint32_t count, const NextPanel& next) {
            require(count == width, "width changed");
            auto hits = scan(count, [&]() -> const neuro::fullk::Input* {
                if (cut && pulled == 1) ctrl.interrupt();
                // Exact producer, including both permission checks around prepare.
                const auto* panel = next();
                if (cut && pulled == 1) {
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
            });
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
        require(results.size() == width && pulled == width - unsigned(cut) &&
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
                require(cut && slot == 1 && r.status == Status::cancelled &&
                        !r.tiles_scanned, "wrong cancelled suffix");
                ledger.finish(plan.series, base + slot, AttemptOutcome::cancelled);
                ++t.cancelled;
            }
        }
        if (at_boundary) {
            t.settled = now();
            if (cut) ctrl.finish();
            t.held = snapshot();
            inspect(t.held, t.before, !cut);
            t.sampled = now();
            if (cut) {
                require(t.held.free_bytes > t.before.free_bytes, "release not observable");
                // Leave a bounded observation interval for the external NVML
                // sampler. No active work, excluded from both timing metrics.
                while (now() - t.sampled < 150000000) {
                    worker.check();
                    std::this_thread::sleep_for(std::chrono::milliseconds(2));
                }
                require(compute_suspended() && !ComputeLease(true), "early re-entry");
            }
        }
        if (base == boundary + width) {
            t.after = snapshot();
            inspect(t.after, t.before, true);
        }
    }
    t.end = now();
    require(t.delivered == t.issued && t.issued + t.cancelled == limit &&
            t.cancelled == unsigned(revoke) && t.blocked == t.cancelled &&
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
#ifdef YIELD16_HOST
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
    for (auto name : {"continuous", "yield"})
        require(fs::copy_file(dir / "template", dir / name), "cannot pair initial ledgers");
    const auto a = arm(worker, dir / "continuous", job, initial, false);
    const auto b = arm(worker, dir / "yield", job, initial, true);
    inspect(b.before, a.before, true);
    worker.retire();
    std::cout << "{\"schema\":\"neuro.yield16.v1\",\"backend\":\"" << backend
              << "\",\"pid\":" << getpid() << ",\"width\":" << width
              << ",\"cut_index\":" << boundary << ",\"shape\":[1536,5120,4096],\"continuous\":";
    emit(a);
    std::cout << ",\"yield\":";
    emit(b);
    std::cout << "}" << std::endl;
    if (!std::cout) return 2;
    return b.pending ? 0 : 3;
} catch (const std::exception& e) {
    std::cerr << "yield16: " << e.what() << '\n';
    return 2;
}
