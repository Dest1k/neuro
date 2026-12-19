// SPDX-License-Identifier: MIT
// Linux test with synthetic clocks and a real pipe. Run in a disposable directory.
#include "neuro/inference_gate.hpp"
#include <chrono>
#include <fstream>
#include <iostream>
#include <sstream>
#include <unistd.h>
#include <stdexcept>
using namespace std::chrono;
static std::string calls;
static int tick = -10;
extern "C" steady_clock::time_point __wrap__ZNSt6chrono3_V212steady_clock3nowEv() {
    calls += 's';
    return steady_clock::time_point(milliseconds(tick));
}
extern "C" system_clock::time_point __wrap__ZNSt6chrono3_V212system_clock3nowEv() {
    calls += 'w';
    return system_clock::time_point(milliseconds(10000));
}
extern "C" ssize_t __real_read(int, void*, size_t);
extern "C" ssize_t __real___read_chk(int, void*, size_t, size_t);
extern "C" ssize_t __wrap_read(int fd, void* dst, size_t n) {
    calls += 'r';
    return __real_read(fd, dst, n);
}
extern "C" ssize_t __wrap___read_chk(int fd, void* dst, size_t n, size_t cap) {
    calls += 'r';
    return __real___read_chk(fd, dst, n, cap);
}
void check(bool ok) {
    if (!ok) throw std::runtime_error("unexpected trace or admission");
}
int main(int argc, char**) {
    const bool proof = argc == 2;
    int fd[2];
    check(pipe(fd) == 0);
    std::ostringstream events;
    std::atomic<int> state{-2};
    neuro::host::InferenceGate gate({}, state, nullptr, &events, fd[0]);
    auto test = [&](const char* label, bool allowed, int duty, std::string expected, bool profile=false) {
        std::int64_t elapsed = -1;
        calls.clear();
        bool result = gate.admit_prepared(profile ? &elapsed : nullptr);
        std::cerr << label << " " << calls << " " << result << " " << state << "\n";
        check(result == allowed && state == duty && (!profile || elapsed == 0));
        check(calls == expected);
    };
    const std::string lines = "NIF1 10000 1 0 1\nNIF1 10000 2 1000 0\n";
    check(write(fd[1], lines.data(), lines.size()) == ssize_t(lines.size()));
    test("negative", false, -1, "s");
    test("negative", false, -1, "s");
    tick = 1000;
    test("first-positive", false, 0, "srwswssw");
    test("grant", true, 1000, MODE ? "wrsws" : "swrsws");
    test("empty", true, 1000, MODE ? "rsws" : "srsws");
    test("profile", true, 1000, "ssrsws", true);
    std::ofstream("permit") << "NIF1 10000 1 1000 0\n";
    std::atomic<int> file_state{-2};
    neuro::host::InferenceGate file("permit", file_state);
    calls.clear();
    const auto accepted = file.admit_prepared();
    std::cerr << "file " << calls << " " << accepted << " " << file_state << "\n";
    check(calls == "srsw" && accepted && file_state == 1000);
    if (proof) {
        gate.enable_proof_service();
        test("proof", true, 1000, "srsws");
    }
    tick = 1350;
    test("expiry", false, -1, MODE && !proof ? "rsw" : "srsw");
    close(fd[0]);
    close(fd[1]);
}
