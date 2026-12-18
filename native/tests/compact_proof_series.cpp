// SPDX-License-Identifier: MIT
// Offline, synthetic compact proof timing. Keep proof bytes separate from measurements.
#include "neuro/pearl_proof.hpp"
#include "fixtures/pearl_golden.hpp"

#include <chrono>
#include <iomanip>
#include <iostream>
#include <stdexcept>

int main() {
    using namespace neuro;
    using Clock = std::chrono::steady_clock;
    const auto& fixture = pearl_golden::fixtures.back();
    pearl::Request request;
    request.cert_version = 3;
    request.shape = {1536, 5120};
    request.header.assign(fixture.header.begin(), fixture.header.end());
    request.seed.assign(fixture.seed.begin(), fixture.seed.end());
    request.defer_a_noise = request.narrow_deferred = true;
    // Fixed fixture-only target 0x1e1fffff, also checked with pearl-proof-check.
    proof::Target target{};
    target[2] = 0x1f;
    target[3] = target[4] = 0xff;
    std::cerr << "header_hex ";
    for (auto b : request.header)
        std::cerr << std::hex << std::setfill('0') << std::setw(2) << unsigned(b);
    std::cerr << std::dec << "\nindex attempt build_ns verify_ns\n";
#ifdef NEURO_TEST_PROOF_TIMES
    // Keep clock reads and the measured region identical to the stock series.
    struct Bounds { Clock::time_point start, built, end; };
    Bounds trace[40];
#endif
    for (int k = 0; k < 40; ++k) {
        request.attempt_index = (k * 17) % pearl::max_attempts;
        auto input = pearl::prepare_zero_b(request);
        proof::Tile tile{8 * ((k * 29) % 192), 16 * ((k * 17) % 320)};
        pearl::copy_cached_signal(input.signal_stamp, input.signal_attempt, input.signal_a);
        const auto start = Clock::now();
        const auto raw = proof::build_deferred_plain(request, input, tile);
        const auto built = Clock::now();
        const auto result = proof::verify_plain(request.header, raw, target, request.cert_version);
        const auto end = Clock::now();
#ifdef NEURO_TEST_PROOF_TIMES
        trace[k] = {start, built, end};
#endif
        if (!result.valid) throw std::runtime_error(result.error);
        std::cout << raw << '\n';
        std::cerr << k << ' ' << request.attempt_index << ' '
                  << std::chrono::duration_cast<std::chrono::nanoseconds>(built - start).count() << ' '
                  << std::chrono::duration_cast<std::chrono::nanoseconds>(end - built).count() << '\n';
    }
#ifdef NEURO_TEST_PROOF_TIMES
    const auto ns = [](Clock::time_point t) {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(t.time_since_epoch()).count();
    };
    for (const auto& t : trace)
        std::cerr << "bounds " << ns(t.start) << ' ' << ns(t.built) << ' ' << ns(t.end) << '\n';
#endif
    return std::cout && std::cerr ? 0 : 1;
}
