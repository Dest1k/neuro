// SPDX-License-Identifier: MIT
// Separate system-clock and EAGAIN costs from the rest of admission.
#include "neuro/inference_gate.hpp"
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fcntl.h>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unistd.h>

namespace {
using Clock = std::chrono::steady_clock;
using neuro::host::InferenceGate;
std::uint64_t steady_calls, wall_calls, reads, empty_reads, last_frame_bytes;
int control_fd = -1;
bool counting = false;

std::uint64_t ns(Clock::duration at) {
    return at.count();
}
void check(bool condition) {
    if (!condition) throw std::runtime_error("clock check failed");
}
std::string frame(int seq, int duty, bool trim = false) {
    const auto wall = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
    return "NIF1 " + std::to_string(wall) + " " + std::to_string(seq) + " " +
           std::to_string(duty) + (trim ? " 1\n" : " 0\n");
}
void send(int fd, const std::string& line) {
    check(::write(fd, line.data(), line.size()) == ssize_t(line.size()));
}
void observe_read(int fd, ssize_t result) {
    if (counting && fd == control_fd) {
        ++reads;
        if (result < 0 && errno == EAGAIN) ++empty_reads;
    }
    if (fd == control_fd && result > 0) last_frame_bytes = static_cast<std::uint64_t>(result);
}
} // namespace

extern "C" Clock::time_point __real__ZNSt6chrono3_V212steady_clock3nowEv();
extern "C" std::chrono::system_clock::time_point __real__ZNSt6chrono3_V212system_clock3nowEv();
extern "C" ssize_t __real_read(int, void*, std::size_t);
extern "C" ssize_t __real___read_chk(int, void*, std::size_t, std::size_t);

extern "C" Clock::time_point __wrap__ZNSt6chrono3_V212steady_clock3nowEv() {
    if (counting) ++steady_calls;
    return __real__ZNSt6chrono3_V212steady_clock3nowEv();
}
extern "C" std::chrono::system_clock::time_point __wrap__ZNSt6chrono3_V212system_clock3nowEv() {
    if (counting) ++wall_calls;
    return __real__ZNSt6chrono3_V212system_clock3nowEv();
}
extern "C" ssize_t __wrap_read(int fd, void* data, std::size_t size) {
    const auto result = __real_read(fd, data, size);
    observe_read(fd, result);
    return result;
}
extern "C" ssize_t __wrap___read_chk(int fd, void* data, std::size_t size, std::size_t capacity) {
    const auto result = __real___read_chk(fd, data, size, capacity);
    observe_read(fd, result);
    return result;
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    const std::string mode = argv[1];
    const auto root = std::filesystem::path(argv[2]);
    std::filesystem::create_directories(root);
    constexpr int iterations = 20000;
    std::uint64_t elapsed = 0;
    if (mode == "steady" || mode == "wall") {
        const auto begin = __real__ZNSt6chrono3_V212steady_clock3nowEv();
        if (mode == "steady") {
            for (int i = 0; i < iterations; ++i) (void)__real__ZNSt6chrono3_V212steady_clock3nowEv();
        } else {
            for (int i = 0; i < iterations; ++i) (void)__real__ZNSt6chrono3_V212system_clock3nowEv();
        }
        elapsed = ns(__real__ZNSt6chrono3_V212steady_clock3nowEv() - begin);
    } else if (mode == "read") {
        int fds[2];
        check(::pipe(fds) == 0);
        control_fd = fds[0];
        check(::fcntl(fds[0], F_SETFL, O_NONBLOCK) == 0);
        char data[64];
        const auto begin = __real__ZNSt6chrono3_V212steady_clock3nowEv();
        for (int i = 0; i < iterations; ++i) {
            const auto result = __real_read(fds[0], data, sizeof data);
            check(result < 0 && errno == EAGAIN);
        }
        elapsed = ns(__real__ZNSt6chrono3_V212steady_clock3nowEv() - begin);
        ::close(fds[0]);
        ::close(fds[1]);
    } else {
        int fds[2];
        check(::pipe(fds) == 0);
        control_fd = fds[0];
        std::atomic<int> state{-2};
        std::ostringstream events;
        InferenceGate gate({}, state, nullptr, &events, fds[0]);
        send(fds[1], frame(1, 0, true));
        send(fds[1], frame(2, 1000));
        check(!gate.admit_prepared() && state == 0);
        check(gate.admit_prepared() && state == 1000);
        steady_calls = wall_calls = reads = empty_reads = 0;
        counting = mode == "counted";
        const auto begin = __real__ZNSt6chrono3_V212steady_clock3nowEv();
        int next_seq = 3;
        for (int i = 0; i < iterations; ++i) {
            if (i && i % 1000 == 0) {
                const bool prior = counting;
                counting = false;
                send(fds[1], frame(next_seq++, 1000));
                check(gate.admit_prepared());
                counting = prior;
            }
            check(gate.admit_prepared());
        }
        elapsed = ns(__real__ZNSt6chrono3_V212steady_clock3nowEv() - begin);
        counting = false;
        check(empty_reads == static_cast<std::uint64_t>(iterations) || mode == "plain");
        check(reads == static_cast<std::uint64_t>(iterations) || mode == "plain");
        check(steady_calls != 0 || mode == "plain");
        check(wall_calls != 0 || mode == "plain");
        send(fds[1], frame(next_seq++, 0));
        check(!gate.admit_prepared() && state == 0);
        const auto grant = next_seq++;
        send(fds[1], frame(grant, 1000));
        check(gate.admit_prepared() && state == 1000);
        const auto started = gate.begin_compute();
        gate.finish(started);
        gate.confirm_attempt(false);
        check(events.str().find("NRESUME1 " + std::to_string(grant) + " ") != std::string::npos);
        ::close(fds[0]);
        ::close(fds[1]);
    }
    std::ofstream out(root / "result.json");
    out << "{\"schema\":\"neuro.pipeclock22.result.v1\",\"mode\":\"" << mode
        << "\",\"iterations\":" << iterations << ",\"elapsed_ns\":" << elapsed
        << ",\"steady_calls\":" << steady_calls << ",\"wall_calls\":" << wall_calls
        << ",\"reads\":" << reads << ",\"empty_reads\":" << empty_reads
        << ",\"last_frame_bytes\":" << last_frame_bytes << "}\n";
    std::cout << mode << " elapsed_ns " << elapsed << " steady " << steady_calls
              << " wall " << wall_calls << " empty " << empty_reads << '\n';
}
