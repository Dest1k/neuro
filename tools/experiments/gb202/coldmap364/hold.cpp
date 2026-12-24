// SPDX-License-Identifier: MIT
// A private pipe carries HOLD only. No pool, compute callback or CUDA.
#include "cost.hpp"
#include "neuro/inference_gate.hpp"
#include "neuro/pearl_input.hpp"

#include <algorithm>
#include <atomic>
#include <functional>
#include <chrono>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unistd.h>

#if !defined(NEURO_DECODE_ONCE) || NEURO_DECODE_ONCE != 1
#error "compile the gate with NEURO_DECODE_ONCE=1"
#endif

namespace {
using namespace std::chrono;
using Ns = std::int64_t;
Ns tick() { return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count(); }

void verify(bool value, int line) {
    if (!value) throw std::runtime_error("invalid HOLD sample at line " + std::to_string(line));
}

#define check(expr) verify((expr), __LINE__)

struct Pipe {
    int fd[2];
    Pipe() { check(::pipe(fd) == 0); }
    ~Pipe() { ::close(fd[0]); ::close(fd[1]); }
    void hold(int sequence, bool trim = false) {
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto frame = "NIF1 " + std::to_string(ms) + " " + std::to_string(sequence) + (trim ? " 0 1\n" : " 0 0\n");
        check(::write(fd[1], frame.data(), frame.size()) == ssize_t(frame.size()));
    }
};
}

int main() {
    std::array<Ns, 1001> empty{};
    for (auto& sample : empty) {
        const auto enter = tick();
        sample = tick() - enter;
    }
    std::sort(empty.begin(), empty.end());
    std::cerr << "empty bracket median ns " << empty[empty.size()/2] << '\n';
    Pipe input;
    std::ostringstream events;
    std::atomic<int> state{-1};
    std::atomic<std::uint64_t> tiles{0};
    neuro::host::InferenceGate gate({}, state, nullptr, &events, input.fd[0], &tiles,
                                    std::string(32, 'b'));
    input.hold(1, true);
    check(!gate.admit_prepared() && state == 0 &&
          events.str().find("NDRAIN2 1 ") != std::string::npos);
    neuro::pearl::Request request;
    request.shape = {1536, 5120};
    request.header.assign(neuro::pearl::header_bytes, 42);
    request.seed.assign(neuro::pearl::attempt_seed_bytes, 19);
    request.defer_a_noise = request.narrow_deferred = true;
    std::cout << "job,attempt,calls,prepare_ns,service_bracket_ns,largest_bracket_ns\n";
    for (int job = 0; job != 8; ++job) {
        request.header[0] = static_cast<std::uint8_t>(job);
        for (unsigned attempt = 0; attempt != 2; ++attempt) {
            request.attempt_index = attempt;
            const int seq = 2 * job + int(attempt) + 2;
            input.hold(seq);
            check(gate.warm_hold() && state == 0 && !tiles);
            check(events.str().find("NDRAIN2 " + std::to_string(seq) + " ") != std::string::npos);
            unsigned calls = 0;
            Ns longest = 0;
            Cold364 cost;
            const std::function<void()> control = [&] {
                const auto enter = tick();
                gate.service_control();
                const auto leave = tick();
                cost.service(enter, leave);
                if (leave - enter > longest) longest = leave - enter;
                ++calls;
            };
            // Only stage 1..2 is observed. Collapse the unused intervals.
            const auto start = tick();
            cost.mark(0, start);
            cost.mark(1, start);
            const auto prepared = neuro::pearl::prepare_zero_b(request, control);
            const auto end = tick();
            for (unsigned i = 2; i < 6; ++i) cost.mark(i, end);
            std::array<Ns, 6> out{};
            check(cost.finish(out) && out[1] + out[2] == end - start && calls);
            check(prepared.signal_attempt == attempt && !prepared.signal_a.empty());
            check(gate.warm_hold() && state == 0 && !tiles);
            std::cout << job << ',' << attempt << ',' << calls << ',' << end - start << ','
                      << out[2] << ',' << longest << '\n';
        }
    }
    check(events.str().find("NRESUME1") == std::string::npos);
}
