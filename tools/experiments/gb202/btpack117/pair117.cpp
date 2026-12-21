// SPDX-License-Identifier: MIT
// CPU-only experiment. Force a device miss on every upload. The simulated
// stream may still be reading a packed source when the current job changes.
#include "neuro/pearl_input.hpp"
#include "compact_layout.cuh"
#include <chrono>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <utility>
#include <vector>

namespace neuro {
namespace baseline {
#include "upload.inc"
}
using Input = pearl::PreparedInput;
using Bytes = std::vector<std::int8_t>;
using Clock = std::chrono::steady_clock;
constexpr int columns = 5120;
constexpr std::size_t count = columns * fullk::inner;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

Input prepare(int job, unsigned index) {
    pearl::Request r;
    r.shape = {1536, columns};
    r.header.assign(pearl::header_bytes, 0x33);
    r.header[0] = static_cast<std::uint8_t>(job);
    r.seed.assign(pearl::attempt_seed_bytes, 0x5a);
    r.attempt_index = index;
    r.defer_a_noise = r.narrow_deferred = true;
    return pearl::prepare_zero_b(r, [] {});
}

Bytes pack(const Input& input) {
    baseline::Uploads u;
    const auto* p = baseline::prepare_bt_upload(u, input.noisy, true, count);
    check(p == u.bt_fallback.data() && u.bt_fallback.size() == count, "invalid baseline");
    return std::move(u.bt_fallback);
}

// One synchronous issuer and one stream. Only a successful drain of that
// stream covers all its reads. No per-copy tokens or individual decrements.
struct PackedPanel {
    Bytes bytes;
    pearl::Digest job{}, seed{};
    std::uint64_t stamp = 0;
    bool pending = false;

    template<class Wait>
    void drain(Wait wait) {
        if (pending) {
            wait();
            pending = false;
        }
    }

    bool acquire(const Input& input) {
        const auto generation = input.noisy.bt_resident_stamp;
        if (!generation || !input.noisy.bt.empty() || input.noisy.shape.cols != columns ||
            input.noisy.shape.rows != 1536)
            throw std::invalid_argument("not the narrow compact input");
        if (generation == stamp && job == input.job_key && seed == input.b_noise_seed &&
            bytes.size() == count) {
            // The producer can rotate its process cache before this reader
            // sees a replacement. Match the baseline's validity check.
            const auto view = pearl::snapshot_cached_noisy_bt(generation, count);
            return true;
        }
        if (pending) throw std::logic_error("old stream reads outstanding");
        Bytes{}.swap(bytes);
        bytes = pack(input);
        stamp = generation;
        job = input.job_key;
        seed = input.b_noise_seed;
        return false;
    }
};

template<class Error, class F>
void rejects(F fn, const char* message) {
    try { fn(); }
    catch (const Error&) { return; }
    throw std::runtime_error(message);
}

void controls() {
    PackedPanel p;
    const auto old = prepare(1, 16);
    check(!p.acquire(old), "cold hit");
    const auto expected = p.bytes;
    p.pending = true;
    check(p.acquire(old), "immutable source not reused");
    auto bad = old;
    bad.noisy.shape.cols -= 128;
    rejects<std::invalid_argument>([&]{ p.acquire(bad); }, "wrong shape");
    bad = old;
    bad.noisy.bt_resident_stamp = 0;
    rejects<std::invalid_argument>([&]{ p.acquire(bad); }, "zero stamp");
    bad = old;
    bad.job_key[0] ^= 1;
    rejects<std::logic_error>([&]{ p.acquire(bad); }, "different job reused");
    bad = old;
    bad.b_noise_seed[0] ^= 1;
    rejects<std::logic_error>([&]{ p.acquire(bad); }, "different seed reused");

    const auto next = prepare(2, 0);
    rejects<std::invalid_argument>([&]{ pack(old); }, "baseline accepted stale generation");
    rejects<std::invalid_argument>([&]{ p.acquire(old); }, "candidate accepted stale generation");
    rejects<std::runtime_error>([&]{
        p.drain([]{ throw std::runtime_error("simulated wait failure"); });
    }, "drain failure ignored");
    rejects<std::logic_error>([&]{ p.acquire(next); }, "replaced before full drain");
    int waits = 0;
    const auto wait = [&]{ check(p.bytes == expected, "source changed before drain"); ++waits; };
    p.drain(wait);
    p.drain(wait);
    check(waits == 1 && !p.pending, "invalid drain count");
    check(!p.acquire(next) && p.bytes == pack(next), "replacement mismatch");
}

void compare(int pair, bool reversed) {
    PackedPanel p;
    auto sample = [&](const Input& input, const char* phase, bool expected) {
        Bytes ref;
        bool hit = false;
        const auto measure = [](auto fn) {
            const auto t = Clock::now();
            fn();
            return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - t).count();
        };
        const auto current = [&]{ ref = pack(input); };
        const auto candidate = [&]{ hit = p.acquire(input); };
        const auto a = reversed ? measure(candidate) : measure(current);
        const auto b = reversed ? measure(current) : measure(candidate);
        check(hit == expected && p.bytes == ref, "wrong generation, reuse or content");
        p.pending = true;
        p.drain([]{});
        std::cout << pair << ',' << (reversed ? "BA" : "AB") << ',' << phase << ','
                  << (reversed ? b : a) << ',' << (reversed ? a : b) << ',' << hit << '\n';
    };
    const int job = 3 + 2 * pair;
    sample(prepare(job, 16), "cold16", false);
    sample(prepare(job, 18), "resume18", true);
    sample(prepare(job + 1, 0), "change0", false);
    sample(prepare(job + 1, 1), "repeat1", true);
}
} // namespace neuro

int main() {
    try {
        neuro::controls();
        std::cout << "pair,order,phase,current_ns,candidate_ns,reused\n";
        for (int i = 0; i < 12; ++i) neuro::compare(i, i % 4 == 1 || i % 4 == 2);
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
