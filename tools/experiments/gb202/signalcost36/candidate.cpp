// SPDX-License-Identifier: MIT
// Compare stock, fresh-independent and reused-independent series preparation cost.
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>
#include "pearl_input.cpp"

namespace {
using Clock = std::chrono::steady_clock;
using neuro::pearl::PreparedInput;
using neuro::pearl::Request;
using Seed = neuro::pearl::Digest;
std::size_t checks = 0;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}
Request request_for(const Seed& seed, std::uint32_t index) {
    Request request;
    request.shape = {1536, 5120};
    request.header.assign(neuro::pearl_golden::fixed_header.begin(), neuro::pearl_golden::fixed_header.end());
    request.seed.assign(seed.begin(), seed.end());
    request.cert_version = 3;
    request.attempt_index = index;
    request.defer_a_noise = request.narrow_deferred = true;
    return request;
}
Seed previous_seed(std::uint64_t number) {
    auto seed = neuro::pearl_golden::fixed_seed;
    for (unsigned i = 0; i < 8; ++i) seed[24 + i] ^= static_cast<std::uint8_t>(number >> (8 * i));
    return seed;
}
Seed next_seed(std::uint64_t number) {
    auto seed = previous_seed(number);
    seed[0] ^= 0x80;
    return seed;
}
std::string hex(const Seed& seed) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string out(64, '0');
    for (std::size_t i = 0; i < seed.size(); ++i) {
        out[2 * i] = digits[seed[i] >> 4];
        out[2 * i + 1] = digits[seed[i] & 15];
    }
    return out;
}
std::uint64_t elapsed(Clock::time_point begin) {
    return static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin).count());
}

using namespace neuro::pearl;
using Owner = std::unique_ptr<SignalCommitment>;
constexpr auto last = max_attempts - 1;
constexpr std::size_t bytes = 1536 * neuro::fullk::inner;
constexpr std::size_t bt_bytes = 5120 * neuro::fullk::inner;
enum class Mode { stock, fresh, reuse };
const char* name(Mode mode) {
    return mode == Mode::stock ? "stock" : mode == Mode::fresh ? "fresh" : "reuse";
}

struct Series {
    Seed prior;
    Seed next;
    Seed retired;
    explicit Series(std::uint64_t id) : prior(previous_seed(id)), next(next_seed(id)), retired(prior) {
        retired[1] ^= 0x40;
    }
};

struct Reference {
    PreparedInput prior;
    PreparedInput next;
    std::vector<std::int8_t> prior_bytes;
    std::vector<std::int8_t> next_bytes;
    std::vector<std::int8_t> bt;
};
PreparedInput finish(const Seed& seed) {
    (void)prepare_zero_b(request_for(seed, last - 1));
    auto p = prepare_zero_b(request_for(seed, last));
    require(p.signal_attempt == last && p.signal_a.size() == neuro::fullk::inner &&
            p.mutation_rows.size() == max_attempts, "expected a real narrow 62 to 63");
    return p;
}
Reference reference(const Series& s) {
    Reference ref;
    ref.prior = finish(s.prior);
    copy_cached_signal(ref.prior.signal_stamp, last, ref.prior_bytes);
    ref.next = prepare_zero_b(request_for(s.next, 0));
    copy_cached_signal(ref.next.signal_stamp, 0, ref.next_bytes);
    copy_cached_noisy_bt(ref.next.noisy.bt_resident_stamp, ref.bt);
    require(ref.prior_bytes.size() == bytes && ref.next_bytes.size() == bytes &&
            ref.next.signal_a.size() == neuro::fullk::inner && ref.bt.size() == bt_bytes,
            "incomplete stock reference");
    return ref;
}

// Test-only. All swaps, replay and donor calls happen under the adapter mutex.
void exchange_owner(Owner& spare) {
    std::lock_guard<std::mutex> lock(donor_config_mutex);
    process_cache().signal.swap(spare);
}
void compare(const Reference& ref, const Request& next, std::uint64_t stamp) {
    auto actual = prepare_zero_b(next);
    const auto& expected = ref.next;
    require(actual.signal_stamp == stamp && actual.signal_attempt == 0 &&
            actual.signal_a == expected.signal_a && actual.signal_bt.empty() &&
            actual.noisy.a.empty() && actual.noisy.bt.empty(), "A0 delivery or stamp differs");
    require(actual.job_key == expected.job_key && actual.commitment_a == expected.commitment_a &&
            actual.commitment_b == expected.commitment_b && actual.a_noise_seed == expected.a_noise_seed &&
            actual.b_noise_seed == expected.b_noise_seed && actual.row_seed == expected.row_seed &&
            actual.changed_row == expected.changed_row && actual.mutation_rows == expected.mutation_rows &&
            actual.noisy.bt_resident_stamp == expected.noisy.bt_resident_stamp, "metadata differs");
    std::vector<std::int8_t> signal, bt;
    copy_cached_signal(stamp, 0, signal);
    copy_cached_noisy_bt(actual.noisy.bt_resident_stamp, bt);
    require(signal == ref.next_bytes && bt == ref.bt, "full A or Bt differs");
    const auto repeat = prepare_zero_b(next);
    require(repeat.signal_stamp == stamp && repeat.signal_a.empty(), "A0 issued twice");
}

struct Times {
    std::uint64_t prepare_ns = 0;
    std::uint64_t release_ns = 0;
};
Times run_mode(Mode mode, const Series& s, const Reference& ref) {
    // All three arms begin with the same two completed owners. Park a genuinely
    // different A63 before preparing the active A63, even in the stock arm.
    auto retired = finish(s.retired);
    auto spare = std::make_unique<SignalCommitment>();
    exchange_owner(spare);
    const auto prior = finish(s.prior);
    const auto next = request_for(s.next, 0);
    validate_request(next);
    Times times;
    Owner fresh;
    std::uint64_t stamp = 0;
    {
        std::lock_guard<std::mutex> lock(donor_config_mutex);
        auto& cache = process_cache();
        auto& active = cache.active_signal();
        require(active.stamp == prior.signal_stamp && active.attempt == last &&
                active.job_key == ref.prior.job_key && active.seed == s.prior && active.hash &&
                active.signal.size() == bytes && valid_mutations(active), "active series not ready");
        require(spare->stamp == retired.signal_stamp && spare->stamp != active.stamp &&
                spare->seed == s.retired && s.retired != s.prior && s.retired != s.next &&
                spare->job_key == active.job_key && spare->attempt == last && valid_mutations(*spare) &&
                spare->signal.size() == bytes && spare->hash && spare->hash != active.hash,
                "retired series not independent");
        const auto key = prior.job_key;
        const auto* old_tree = active.hash;
        const auto* old_a = active.signal.data();
        const auto* spare_tree = spare->hash;
        const auto* spare_a = spare->signal.data();
        auto* target = mode == Mode::stock ? &active : spare.get();
        // Timed region ends before checking any result or publishing a forecast.
        const auto start = Clock::now();
        if (mode == Mode::fresh) {
            fresh = std::make_unique<SignalCommitment>();
            target = fresh.get();
        }
        replay_signal(*target, next, key, s.next);
        times.prepare_ns = elapsed(start);

        stamp = target->stamp;
        require(stamp && stamp != prior.signal_stamp && stamp != retired.signal_stamp &&
                stamp != ref.next.signal_stamp && target->attempt == 0 && valid_mutations(*target) &&
                target->hash && target->seed == s.next, "invalid target or reused stamp");
        if (mode == Mode::stock) {
            require(target->hash == old_tree && target->signal.data() == old_a, "lost active tree");
        } else {
            require(active.hash == old_tree && active.signal.data() == old_a &&
                    active.stamp == prior.signal_stamp && active.attempt == last &&
                    active.signal == ref.prior_bytes && active.commitment == ref.prior.commitment_a &&
                    active.mutation_rows == ref.prior.mutation_rows, "A63 changed before adoption");
            if (mode == Mode::reuse) {
                require(target->hash == spare_tree && target->signal.data() == spare_a, "lost retired tree");
                cache.signal.swap(spare);
            } else {
                cache.signal.swap(fresh);
            }
            require(cache.signal.get() == target, "wrong adoption");
        }
        // Direct replay bypassed the ordinary first read, including for stock.
        cache.unread_stamp = stamp;
        if (fresh) {
            const auto begin_release = Clock::now();
            fresh.reset(); // displaced A63, timed separately
            times.release_ns = elapsed(begin_release);
        }
    }
    compare(ref, next, stamp);
    return times;
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    std::ofstream out(argv[1]);
    out << "series,iteration,order,mode,previous_seed,next_seed,retired_seed,prepare_ns,release_ns\n";
    const std::array<std::array<Mode, 3>, 6> orders{{
        {Mode::stock, Mode::fresh, Mode::reuse},
        {Mode::stock, Mode::reuse, Mode::fresh},
        {Mode::fresh, Mode::stock, Mode::reuse},
        {Mode::fresh, Mode::reuse, Mode::stock},
        {Mode::reuse, Mode::stock, Mode::fresh},
        {Mode::reuse, Mode::fresh, Mode::stock},
    }};
    for (int series = 0; series < 6; ++series) {
        for (int i = -2; i < 24; ++i) {
            const Series seeds(i < 0 ? 1000 + i : i);
            const auto ref = reference(seeds);
            const auto& order = orders[(i + 6 + series) % orders.size()];
            int position = 0;
            for (const auto mode : order) {
                const auto t = run_mode(mode, seeds, ref);
                if (i < 0) continue;
                out << series << ',' << i << ',' << position++ << ',' << name(mode) << ','
                    << hex(seeds.prior) << ',' << hex(seeds.next) << ',' << hex(seeds.retired)
                    << ',' << t.prepare_ns << ',' << t.release_ns << '\n';
            }
        }
        out.flush();
        if (!out) throw std::runtime_error("raw write failed");
    }
    out.close();
    if (!out) throw std::runtime_error("raw close failed");
    std::cout << "PASS " << checks << " checks, 6 x 24 matched triples, 2 warmups per series\n";
}
