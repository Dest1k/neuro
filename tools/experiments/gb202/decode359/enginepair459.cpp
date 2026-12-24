// SPDX-License-Identifier: MIT
// Isolated CPU stand: EngineStats layout under compute and network stat writes.
#include "neuro/miner_engine.hpp"

#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <mutex>
#include <thread>

namespace {

using Clock = std::chrono::steady_clock;
using EngineStats = neuro::host::EngineStats;

constexpr std::uint64_t kMisses = std::uint64_t{1} << 20;
constexpr std::uint64_t kTilesPerMiss = 1;
constexpr std::uint64_t kMissesPerRarePacket = 1024;
constexpr std::size_t kPairs = 6;

static_assert(kMisses % kMissesPerRarePacket == 0,
              "rare network packets must be an integral total");

enum class Scenario {
    None,
    Rare,
    Equal,
};

std::uint64_t network_packets(Scenario scenario) noexcept {
    switch (scenario) {
    case Scenario::None:
        return 0;
    case Scenario::Rare:
        return kMisses / kMissesPerRarePacket;
    case Scenario::Equal:
        return kMisses;
    }
    return 0;
}

const char* scenario_name(Scenario scenario) noexcept {
    switch (scenario) {
    case Scenario::None:
        return "none";
    case Scenario::Rare:
        return "rare";
    case Scenario::Equal:
        return "equal";
    }
    return "none";
}

void record_miss(std::atomic<std::uint64_t>& misses,
                 std::atomic<std::uint64_t>& tiles,
                 std::atomic<std::uint64_t>& attempts) noexcept {
    misses.fetch_add(1, std::memory_order_relaxed);
    tiles.fetch_add(kTilesPerMiss, std::memory_order_relaxed);
    attempts.fetch_add(1, std::memory_order_relaxed);
}

void record_packet(std::atomic<std::uint64_t>& submits,
                   std::atomic<std::uint64_t>& accepted,
                   std::atomic<std::uint64_t>& jobs) noexcept {
    submits.fetch_add(1, std::memory_order_seq_cst);
    accepted.fetch_add(1, std::memory_order_seq_cst);
    jobs.fetch_add(1, std::memory_order_seq_cst);
}

struct Totals {
    std::uint64_t misses = 0;
    std::uint64_t tiles = 0;
    std::uint64_t attempts = 0;
    std::uint64_t submits = 0;
    std::uint64_t accepted = 0;
    std::uint64_t jobs = 0;
};

bool totals_match(const Totals& totals, std::uint64_t packets) noexcept {
    return totals.misses == kMisses
        && totals.tiles == kMisses * kTilesPerMiss
        && totals.attempts == kMisses
        && totals.submits == packets
        && totals.accepted == packets
        && totals.jobs == packets;
}

struct alignas(64) EngineLayout {
    alignas(64) EngineStats stats{};

    static constexpr const char* name = "engine";

    void miss() noexcept {
        record_miss(stats.misses, stats.tiles, stats.attempts);
    }

    void packet() noexcept {
        record_packet(stats.submits, stats.accepted, stats.jobs);
    }

    Totals totals() const noexcept {
        return {
            stats.misses.load(std::memory_order_relaxed),
            stats.tiles.load(std::memory_order_relaxed),
            stats.attempts.load(std::memory_order_relaxed),
            stats.submits.load(std::memory_order_relaxed),
            stats.accepted.load(std::memory_order_relaxed),
            stats.jobs.load(std::memory_order_relaxed),
        };
    }
};

struct alignas(64) ControlLayout {
    struct alignas(64) ComputeSlot {
        std::atomic<std::uint64_t> misses{0};
        std::atomic<std::uint64_t> tiles{0};
        std::atomic<std::uint64_t> attempts{0};
    };

    struct alignas(64) NetworkSlot {
        std::atomic<std::uint64_t> submits{0};
        std::atomic<std::uint64_t> accepted{0};
        std::atomic<std::uint64_t> jobs{0};
    };

    ComputeSlot compute;
    NetworkSlot network;

    static constexpr const char* name = "control";

    void miss() noexcept {
        record_miss(compute.misses, compute.tiles, compute.attempts);
    }

    void packet() noexcept {
        record_packet(network.submits, network.accepted, network.jobs);
    }

    Totals totals() const noexcept {
        return {
            compute.misses.load(std::memory_order_relaxed),
            compute.tiles.load(std::memory_order_relaxed),
            compute.attempts.load(std::memory_order_relaxed),
            network.submits.load(std::memory_order_relaxed),
            network.accepted.load(std::memory_order_relaxed),
            network.jobs.load(std::memory_order_relaxed),
        };
    }
};

static_assert(alignof(EngineLayout) >= 64,
              "EngineStats object base must be 64-byte aligned");
static_assert(alignof(ControlLayout) >= 64,
              "control base must be 64-byte aligned");
static_assert(alignof(ControlLayout::ComputeSlot) >= 64,
              "compute slot must be 64-byte aligned");
static_assert(sizeof(ControlLayout::ComputeSlot) >= 64,
              "compute slot must occupy at least 64 bytes");
static_assert(alignof(ControlLayout::NetworkSlot) >= 64,
              "network slot must be 64-byte aligned");
static_assert(sizeof(ControlLayout::NetworkSlot) >= 64,
              "network slot must occupy at least 64 bytes");

struct FieldOffsets {
    std::size_t misses = 0;
    std::size_t tiles = 0;
    std::size_t attempts = 0;
    std::size_t submits = 0;
    std::size_t accepted = 0;
    std::size_t jobs = 0;
};

std::size_t relative_offset(const void* base, const void* field) noexcept {
    return static_cast<std::size_t>(
        reinterpret_cast<std::uintptr_t>(field)
        - reinterpret_cast<std::uintptr_t>(base));
}

FieldOffsets engine_offsets(const EngineLayout& layout) noexcept {
    const void* base = &layout.stats;
    return {
        relative_offset(base, &layout.stats.misses),
        relative_offset(base, &layout.stats.tiles),
        relative_offset(base, &layout.stats.attempts),
        relative_offset(base, &layout.stats.submits),
        relative_offset(base, &layout.stats.accepted),
        relative_offset(base, &layout.stats.jobs),
    };
}

FieldOffsets control_offsets(const ControlLayout& layout) noexcept {
    const void* base = &layout;
    return {
        relative_offset(base, &layout.compute.misses),
        relative_offset(base, &layout.compute.tiles),
        relative_offset(base, &layout.compute.attempts),
        relative_offset(base, &layout.network.submits),
        relative_offset(base, &layout.network.accepted),
        relative_offset(base, &layout.network.jobs),
    };
}

class StartGate {
public:
    void arrive() {
        std::unique_lock<std::mutex> lock(mutex_);
        ++ready_;
        condition_.notify_all();
        condition_.wait(lock, [this] { return go_; });
    }

    void wait_ready(std::size_t count) {
        std::unique_lock<std::mutex> lock(mutex_);
        condition_.wait(lock, [this, count] { return ready_ == count; });
    }

    void release() {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            go_ = true;
        }
        condition_.notify_all();
    }

private:
    std::mutex mutex_;
    std::condition_variable condition_;
    std::size_t ready_ = 0;
    bool go_ = false;
};

struct LoopTime {
    std::uint64_t start_ns = 0;
    std::uint64_t end_ns = 0;
};

struct RunResult {
    Totals totals;
    LoopTime compute;
    LoopTime network;
    bool has_network = false;
    std::uint64_t run_ns = 0;
    bool ok = false;
};

std::uint64_t relative_ns(Clock::time_point point,
                          Clock::time_point origin) noexcept {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            point - origin).count());
}

template <class Layout>
RunResult run_case(Scenario scenario) {
    Layout layout{};
    const std::uint64_t packets = network_packets(scenario);
    const bool has_network = packets != 0;
    StartGate gate;
    std::array<LoopTime, 2> loop_times{};
    std::thread compute_thread;
    std::thread network_thread;
    Clock::time_point origin;

    compute_thread = std::thread([&] {
        gate.arrive();
        const Clock::time_point started = Clock::now();
        for (std::uint64_t miss = 0; miss < kMisses; ++miss) {
            layout.miss();
        }
        const Clock::time_point finished = Clock::now();
        loop_times[0].start_ns = relative_ns(started, origin);
        loop_times[0].end_ns = relative_ns(finished, origin);
    });

    if (has_network) {
        network_thread = std::thread([&] {
            gate.arrive();
            const Clock::time_point started = Clock::now();
            for (std::uint64_t packet = 0; packet < packets; ++packet) {
                layout.packet();
            }
            const Clock::time_point finished = Clock::now();
            loop_times[1].start_ns = relative_ns(started, origin);
            loop_times[1].end_ns = relative_ns(finished, origin);
        });
    }

    const std::size_t active_threads = has_network ? 2 : 1;
    gate.wait_ready(active_threads);
    origin = Clock::now();
    gate.release();
    compute_thread.join();
    if (has_network) {
        network_thread.join();
    }
    const Clock::time_point joined = Clock::now();

    RunResult result;
    result.totals = layout.totals();
    result.compute = loop_times[0];
    result.network = loop_times[1];
    result.has_network = has_network;
    result.run_ns = relative_ns(joined, origin);
    bool ok = totals_match(result.totals, packets);
    ok = ok && result.compute.end_ns >= result.compute.start_ns;
    if (has_network) {
        ok = ok && result.network.end_ns >= result.network.start_ns;
    }
    result.ok = ok;
    return result;
}

std::uint64_t loop_elapsed(const LoopTime& loop) noexcept {
    return loop.end_ns >= loop.start_ns
        ? loop.end_ns - loop.start_ns
        : 0;
}

void print_metadata() {
    EngineLayout engine{};
    ControlLayout control{};
    const FieldOffsets eo = engine_offsets(engine);
    const FieldOffsets co = control_offsets(control);

    std::cout << "{\"kind\":\"layout\""
              << ",\"engine_type\":\"neuro::host::EngineStats\""
              << ",\"engine_size_bytes\":" << sizeof(EngineStats)
              << ",\"engine_type_align_bytes\":" << alignof(EngineStats)
              << ",\"engine_base_align_bytes\":" << alignof(EngineLayout)
              << ",\"control_size_bytes\":" << sizeof(ControlLayout)
              << ",\"control_align_bytes\":" << alignof(ControlLayout)
              << ",\"field_offsets\":{\"engine\":{"
              << "\"misses\":" << eo.misses
              << ",\"tiles\":" << eo.tiles
              << ",\"attempts\":" << eo.attempts
              << ",\"submits\":" << eo.submits
              << ",\"accepted\":" << eo.accepted
              << ",\"jobs\":" << eo.jobs
              << "},\"control\":{"
              << "\"misses\":" << co.misses
              << ",\"tiles\":" << co.tiles
              << ",\"attempts\":" << co.attempts
              << ",\"submits\":" << co.submits
              << ",\"accepted\":" << co.accepted
              << ",\"jobs\":" << co.jobs
              << "}}"
              << ",\"compute_misses\":" << kMisses
              << ",\"tiles_per_miss\":" << kTilesPerMiss
              << ",\"misses_per_rare_packet\":" << kMissesPerRarePacket
              << ",\"memory_orders\":{\"compute\":\"relaxed\","
                 "\"network\":\"seq_cst\"}"
              << "}\n";
}

void print_run(std::size_t pair, std::size_t position, const char* order,
               Scenario scenario, const char* layout,
               std::uint64_t packets, const RunResult& result) {
    std::cout << "{\"kind\":\"run\""
              << ",\"pair\":" << pair
              << ",\"position\":" << position
              << ",\"order\":\"" << order << "\""
              << ",\"scenario\":\"" << scenario_name(scenario) << "\""
              << ",\"layout\":\"" << layout << "\""
              << ",\"network_packets\":" << packets
              << ",\"compute\":{\"start_ns\":" << result.compute.start_ns
              << ",\"end_ns\":" << result.compute.end_ns
              << ",\"elapsed_ns\":" << loop_elapsed(result.compute)
              << "},\"network\":";
    if (result.has_network) {
        std::cout << "{\"start_ns\":" << result.network.start_ns
                  << ",\"end_ns\":" << result.network.end_ns
                  << ",\"elapsed_ns\":" << loop_elapsed(result.network)
                  << '}';
    } else {
        std::cout << "null";
    }
    std::cout << ",\"totals\":{\"misses\":" << result.totals.misses
              << ",\"tiles\":" << result.totals.tiles
              << ",\"attempts\":" << result.totals.attempts
              << ",\"submits\":" << result.totals.submits
              << ",\"accepted\":" << result.totals.accepted
              << ",\"jobs\":" << result.totals.jobs
              << "},\"run_ns\":" << result.run_ns
              << ",\"ok\":" << (result.ok ? "true" : "false")
              << "}\n";
}

template <class Layout>
void execute(std::size_t pair, std::size_t position, const char* order,
             Scenario scenario, bool& all_ok) {
    const RunResult result = run_case<Layout>(scenario);
    all_ok = all_ok && result.ok;
    print_run(pair, position, order, scenario, Layout::name,
              network_packets(scenario), result);
}

}  // namespace

int main() {
    print_metadata();
    constexpr std::array<Scenario, 3> scenarios{
        Scenario::None, Scenario::Rare, Scenario::Equal};
    bool all_ok = true;

    for (std::size_t pair = 0; pair < kPairs; ++pair) {
        const bool engine_first = (pair % 2 == 0);
        const char* order =
            engine_first ? "engine_first" : "control_first";
        for (std::size_t step = 0; step < scenarios.size(); ++step) {
            const Scenario scenario =
                engine_first
                    ? scenarios[step]
                    : scenarios[scenarios.size() - 1 - step];
            if (engine_first) {
                execute<EngineLayout>(
                    pair, 0, order, scenario, all_ok);
                execute<ControlLayout>(
                    pair, 1, order, scenario, all_ok);
            } else {
                execute<ControlLayout>(
                    pair, 0, order, scenario, all_ok);
                execute<EngineLayout>(
                    pair, 1, order, scenario, all_ok);
            }
        }
    }
    return all_ok ? 0 : 1;
}
