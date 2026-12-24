// SPDX-License-Identifier: MIT
// Isolated CPU experiment: four real Counter404 writers, dense versus padded.
#include "publish404.hpp"

#include <array>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <mutex>
#include <thread>
#include <utility>

namespace {

using Clock = std::chrono::steady_clock;
using Snapshot = std::pair<std::uint32_t, std::uint32_t>;

constexpr std::size_t kCounters = 4;
constexpr std::size_t kUpdates = std::size_t{1} << 20;
constexpr std::size_t kPairs = 6;
constexpr std::array<std::size_t, 2> kWriterCounts{1, 4};

struct alignas(64) DenseLayout {
    alignas(64) Counter404 counters[kCounters];

    Counter404& at(std::size_t rank) noexcept {
        return counters[rank];
    }
};

struct alignas(64) SlotLayout {
    struct alignas(64) Slot {
        Counter404 counter;
    };

    Slot slots[kCounters];

    Counter404& at(std::size_t rank) noexcept {
        return slots[rank].counter;
    }
};

static_assert(alignof(DenseLayout) >= 64,
              "dense base must be 64-byte aligned");
static_assert(sizeof(Counter404) * kCounters <= 64,
              "four contiguous counters must occupy one 64-byte span");
static_assert(alignof(SlotLayout::Slot) >= 64,
              "each separate slot must be 64-byte aligned");
static_assert(sizeof(SlotLayout::Slot) >= 64,
              "each separate slot must hold at least 64 bytes");

template <class Layout>
struct LayoutInfo;

template <>
struct LayoutInfo<DenseLayout> {
    static constexpr const char* name = "dense";
    static constexpr std::size_t slot_bytes = sizeof(Counter404);
    static constexpr std::size_t array_bytes = sizeof(DenseLayout);
    static constexpr std::size_t align_bytes = alignof(DenseLayout);
};

template <>
struct LayoutInfo<SlotLayout> {
    static constexpr const char* name = "slots";
    static constexpr std::size_t slot_bytes = sizeof(SlotLayout::Slot);
    static constexpr std::size_t array_bytes = sizeof(SlotLayout);
    static constexpr std::size_t align_bytes = alignof(SlotLayout);
};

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

struct WorkerTime {
    std::uint64_t start_ns = 0;
    std::uint64_t end_ns = 0;
    bool ok = false;
};

struct RunResult {
    std::array<Snapshot, kCounters> snapshots{};
    std::array<WorkerTime, kCounters> workers{};
    std::uint64_t elapsed_ns = 0;
    bool ok = false;
};

template <class Layout>
RunResult run_case(std::size_t writers) {
    Layout layout{};
    StartGate gate;
    std::array<WorkerTime, kCounters> worker_times{};
    std::array<std::thread, kCounters> threads;
    Clock::time_point origin;

    for (std::size_t rank = 0; rank < writers; ++rank) {
        threads[rank] = std::thread([&, rank] {
            gate.arrive();
            const Clock::time_point started = Clock::now();
            bool published = true;
            for (std::size_t update = 0; update < kUpdates; ++update) {
                if (!layout.at(rank).publish(1, 2)) {
                    published = false;
                    break;
                }
            }
            const Clock::time_point finished = Clock::now();
            worker_times[rank].start_ns = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    started - origin).count());
            worker_times[rank].end_ns = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    finished - origin).count());
            worker_times[rank].ok = published;
        });
    }

    gate.wait_ready(writers);
    origin = Clock::now();
    gate.release();
    for (std::size_t rank = 0; rank < writers; ++rank) {
        threads[rank].join();
    }
    const Clock::time_point joined = Clock::now();

    RunResult result;
    result.elapsed_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            joined - origin).count());
    for (std::size_t rank = 0; rank < kCounters; ++rank) {
        result.snapshots[rank] = layout.at(rank).read();
    }

    bool ok = true;
    for (std::size_t rank = 0; rank < kCounters; ++rank) {
        const bool active = rank < writers;
        const std::uint32_t consumed =
            active ? static_cast<std::uint32_t>(kUpdates) : 0;
        const std::uint32_t discarded =
            active ? static_cast<std::uint32_t>(2 * kUpdates) : 0;
        ok = ok && result.snapshots[rank] == Snapshot(consumed, discarded);
        if (active) {
            ok = ok && worker_times[rank].ok;
            ok = ok && worker_times[rank].start_ns
                          <= worker_times[rank].end_ns;
        }
    }
    result.workers = worker_times;
    result.ok = ok;
    return result;
}

void print_result(std::size_t pair, std::size_t position, const char* order,
                  std::size_t writers, const char* name,
                  std::size_t slot_bytes, std::size_t array_bytes,
                  std::size_t align_bytes, const RunResult& result) {
    std::cout << "{\"pair\":" << pair
              << ",\"position\":" << position
              << ",\"order\":\"" << order << "\""
              << ",\"writers\":" << writers
              << ",\"layout\":\"" << name << "\""
              << ",\"counter\":\"Counter404\""
              << ",\"counter_bytes\":" << sizeof(Counter404)
              << ",\"slot_bytes\":" << slot_bytes
              << ",\"array_bytes\":" << array_bytes
              << ",\"align_bytes\":" << align_bytes
              << ",\"updates\":" << kUpdates
              << ",\"snap\":[";
    for (std::size_t rank = 0; rank < kCounters; ++rank) {
        if (rank != 0) {
            std::cout << ',';
        }
        std::cout << '[' << result.snapshots[rank].first << ','
                  << result.snapshots[rank].second << ']';
    }
    std::cout << "],\"workers\":[";
    for (std::size_t rank = 0; rank < writers; ++rank) {
        if (rank != 0) {
            std::cout << ',';
        }
        const WorkerTime& worker = result.workers[rank];
        const std::uint64_t elapsed =
            worker.end_ns >= worker.start_ns
                ? worker.end_ns - worker.start_ns
                : 0;
        std::cout << "{\"rank\":" << rank
                  << ",\"start_ns\":" << worker.start_ns
                  << ",\"end_ns\":" << worker.end_ns
                  << ",\"elapsed_ns\":" << elapsed << '}';
    }
    std::cout << "],\"elapsed_ns\":" << result.elapsed_ns
              << ",\"ok\":" << (result.ok ? "true" : "false") << "}\n";
}

template <class Layout>
void execute(std::size_t pair, std::size_t position, const char* order,
             std::size_t writers, bool& all_ok) {
    const RunResult result = run_case<Layout>(writers);
    all_ok = all_ok && result.ok;
    print_result(pair, position, order, writers,
                 LayoutInfo<Layout>::name,
                 LayoutInfo<Layout>::slot_bytes,
                 LayoutInfo<Layout>::array_bytes,
                 LayoutInfo<Layout>::align_bytes,
                 result);
}

}  // namespace

int main() {
    bool all_ok = true;
    for (std::size_t pair = 0; pair < kPairs; ++pair) {
        const bool dense_first = (pair % 2 == 0);
        const char* order = dense_first ? "dense_first" : "slots_first";
        for (const std::size_t writers : kWriterCounts) {
            if (dense_first) {
                execute<DenseLayout>(pair, 0, order, writers, all_ok);
                execute<SlotLayout>(pair, 1, order, writers, all_ok);
            } else {
                execute<SlotLayout>(pair, 0, order, writers, all_ok);
                execute<DenseLayout>(pair, 1, order, writers, all_ok);
            }
        }
    }
    return all_ok ? 0 : 1;
}
