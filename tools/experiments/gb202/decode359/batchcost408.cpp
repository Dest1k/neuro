#include "discard399.hpp"
#include "publish404.hpp"

#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <iostream>

constexpr std::size_t kRecords = 1000000;
constexpr std::size_t kRepeats = 5;
constexpr std::array<std::size_t, 3> kBudgets{1, 8, 64};

struct Source {
    Source(std::size_t n, std::uint64_t seed) noexcept
        : remaining(n), state(seed)
    {
    }

    bool next() noexcept
    {
        ++next_calls;
        if (remaining == 0) {
            return false;
        }
        --remaining;
        state = state * 6364136223846793005ULL + 1442695040888963407ULL;
        ++next_true;
        if (revoke != nullptr && next_true == revoke_on) {
            revoke->store(true, std::memory_order_release);
        }
        return true;
    }

    void consume() noexcept
    {
        sum += state;
        ++consume_calls;
    }

    std::size_t remaining = 0;
    std::uint64_t state = 0;
    std::uint64_t sum = 0;
    std::size_t next_calls = 0;
    std::size_t next_true = 0;
    std::size_t consume_calls = 0;
    std::atomic<bool>* revoke = nullptr;
    std::size_t revoke_on = 0;
};

struct RunStats {
    std::uint64_t ns = 0;
    std::size_t consumed = 0;
    std::size_t discarded = 0;
    std::size_t next_calls = 0;
    std::size_t next_true = 0;
    std::size_t consume_calls = 0;
    std::size_t remaining = 0;
    std::uint64_t sum = 0;
    std::uint32_t snapshot_consumed = 0;
    std::uint32_t snapshot_discarded = 0;
};

RunStats run_local(std::size_t budget, std::uint64_t seed)
{
    Source source(kRecords, seed);
    std::atomic<bool> revoked{false};
    Counts399 totals;

    auto next = [&source]() noexcept { return source.next(); };
    auto consume = [&source]() noexcept { source.consume(); };

    const auto begin = std::chrono::steady_clock::now();
    const std::size_t batches = kRecords / budget;
    for (std::size_t batch = 0; batch < batches; ++batch) {
        const Counts399 part = discard399(revoked, budget, next, consume);
        totals.consumed += part.consumed;
        totals.discarded += part.discarded;
    }
    const auto end = std::chrono::steady_clock::now();

    RunStats stats;
    stats.ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end - begin)
            .count());
    stats.consumed = totals.consumed;
    stats.discarded = totals.discarded;
    stats.next_calls = source.next_calls;
    stats.next_true = source.next_true;
    stats.consume_calls = source.consume_calls;
    stats.remaining = source.remaining;
    stats.sum = source.sum;
    stats.snapshot_consumed =
        static_cast<std::uint32_t>(totals.consumed);
    stats.snapshot_discarded =
        static_cast<std::uint32_t>(totals.discarded);
    return stats;
}

RunStats run_publish(std::size_t budget, std::uint64_t seed)
{
    Source source(kRecords, seed);
    std::atomic<bool> revoked{false};
    Counter404 counter;

    auto next = [&source]() noexcept { return source.next(); };
    auto consume = [&source]() noexcept { source.consume(); };

    const auto begin = std::chrono::steady_clock::now();
    const std::size_t batches = kRecords / budget;
    for (std::size_t batch = 0; batch < batches; ++batch) {
        const Counts399 part = discard399(revoked, budget, next, consume);
        (void)counter.publish(part.consumed, part.discarded);
    }
    const auto end = std::chrono::steady_clock::now();
    const auto snapshot = counter.read();

    RunStats stats;
    stats.ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end - begin)
            .count());
    stats.consumed = snapshot.first;
    stats.discarded = snapshot.second;
    stats.next_calls = source.next_calls;
    stats.next_true = source.next_true;
    stats.consume_calls = source.consume_calls;
    stats.remaining = source.remaining;
    stats.sum = source.sum;
    stats.snapshot_consumed = snapshot.first;
    stats.snapshot_discarded = snapshot.second;
    return stats;
}

bool verify_normal(const RunStats& local, const RunStats& published)
{
    return local.consumed == kRecords &&
           local.discarded == 0 &&
           local.next_calls == kRecords &&
           local.next_true == kRecords &&
           local.consume_calls == kRecords &&
           local.remaining == 0 &&
           published.consumed == local.consumed &&
           published.discarded == local.discarded &&
           published.next_calls == local.next_calls &&
           published.next_true == local.next_true &&
           published.consume_calls == local.consume_calls &&
           published.remaining == local.remaining &&
           published.sum == local.sum &&
           published.snapshot_consumed == local.snapshot_consumed &&
           published.snapshot_discarded == local.snapshot_discarded;
}

bool verify_revocation(std::uint64_t seed)
{
    {
        std::atomic<bool> revoked{true};
        Source source(16, seed);
        auto next = [&source]() noexcept { return source.next(); };
        auto consume = [&source]() noexcept { source.consume(); };

        const Counts399 part = discard399(revoked, 8, next, consume);
        Counter404 counter;
        const bool published = counter.publish(part.consumed, part.discarded);
        const auto snapshot = counter.read();

        if (part.consumed != 0 || part.discarded != 0 ||
            source.next_calls != 0 || source.next_true != 0 ||
            source.consume_calls != 0 || source.remaining != 16 ||
            !published || snapshot.first != 0 || snapshot.second != 0) {
            return false;
        }
    }

    Source local_source(16, seed);
    std::atomic<bool> local_revoked{false};
    local_source.revoke = &local_revoked;
    local_source.revoke_on = 3;

    auto local_next = [&local_source]() noexcept {
        return local_source.next();
    };
    auto local_consume = [&local_source]() noexcept {
        local_source.consume();
    };
    const Counts399 local_part =
        discard399(local_revoked, 8, local_next, local_consume);

    Source publish_source(16, seed);
    std::atomic<bool> publish_revoked{false};
    publish_source.revoke = &publish_revoked;
    publish_source.revoke_on = 3;

    auto publish_next = [&publish_source]() noexcept {
        return publish_source.next();
    };
    auto publish_consume = [&publish_source]() noexcept {
        publish_source.consume();
    };
    const Counts399 publish_part =
        discard399(publish_revoked, 8, publish_next, publish_consume);
    Counter404 counter;
    const bool published =
        counter.publish(publish_part.consumed, publish_part.discarded);
    const auto snapshot = counter.read();

    return local_part.consumed == 2 && local_part.discarded == 1 &&
           local_source.next_calls == 3 &&
           local_source.next_true == 3 &&
           local_source.consume_calls == 2 &&
           local_source.remaining == 13 &&
           local_revoked.load(std::memory_order_acquire) &&
           publish_part.consumed == 2 && publish_part.discarded == 1 &&
           publish_source.next_calls == 3 &&
           publish_source.next_true == 3 &&
           publish_source.consume_calls == 2 &&
           publish_source.remaining == 13 &&
           publish_revoked.load(std::memory_order_acquire) &&
           published && snapshot.first == 2 && snapshot.second == 1 &&
           local_source.sum == publish_source.sum;
}

void print_stats(std::size_t budget, std::size_t repeat,
                 const char* variant, const RunStats& stats,
                 std::size_t publishes, bool ok)
{
    std::cout << "budget=" << budget
              << " repeat=" << repeat
              << " variant=" << variant
              << " ns=" << stats.ns
              << " records=" << kRecords
              << " batches=" << (kRecords / budget)
              << " publishes=" << publishes
              << " snapshot=" << stats.snapshot_consumed
              << ',' << stats.snapshot_discarded
              << " verify=" << (ok ? "ok" : "FAIL")
              << '\n';
}

int main()
{
    const std::uint64_t base_seed = 0x243f6a8885a308d3ULL;
    bool all_ok = true;
    volatile std::uint64_t sink = 0;

    for (std::size_t repeat = 0; repeat < kRepeats; ++repeat) {
        const bool forward = (repeat % 2 == 0);
        for (std::size_t step = 0; step < kBudgets.size(); ++step) {
            const std::size_t index =
                forward ? step : (kBudgets.size() - 1 - step);
            const std::size_t budget = kBudgets[index];
            const std::uint64_t seed =
                base_seed ^ (static_cast<std::uint64_t>(repeat) << 32) ^
                static_cast<std::uint64_t>(budget);

            RunStats local;
            RunStats published;
            if (forward) {
                local = run_local(budget, seed);
                published = run_publish(budget, seed);
            } else {
                published = run_publish(budget, seed);
                local = run_local(budget, seed);
            }

            const bool ok = verify_normal(local, published);
            all_ok = all_ok && ok;
            sink = sink ^ local.sum ^ published.sum;
            print_stats(budget, repeat, "local", local, 0, ok);
            print_stats(budget, repeat, "publish", published,
                        kRecords / budget, ok);
        }
    }

    const bool revocation_ok = verify_revocation(base_seed);
    std::cout << "revocation_inside_next="
              << (revocation_ok ? "ok" : "FAIL") << '\n';
    return (all_ok && revocation_ok) ? 0 : 1;
}
