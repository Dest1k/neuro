// SPDX-License-Identifier: MIT
// Test-only clock inputs. Link with the unmodified BCEXIT7 gate on Linux/libstdc++.
#include "neuro/inference_gate.hpp"
#include <chrono>
#include <iostream>
#include <sstream>

using namespace std::chrono;
static long long wall_ms, elapsed_ms;

extern "C" system_clock::time_point __wrap__ZNSt6chrono3_V212system_clock3nowEv() noexcept {
    return system_clock::time_point(milliseconds(wall_ms));
}
extern "C" steady_clock::time_point __wrap__ZNSt6chrono3_V212steady_clock3nowEv() noexcept {
    return steady_clock::time_point(milliseconds(elapsed_ms));
}

int main(int argc, char **argv) {
    // The writer holds the other end open until all observations have finished.
    if (argc != 2) return 2;
    std::atomic<int> state{-1};
    std::ostringstream events;
    neuro::host::InferenceGate gate({}, state, nullptr, &events, std::stoi(argv[1]));
    while (std::cin >> wall_ms >> elapsed_ms) {
        const bool ok = gate.admit_prepared();
        if (ok != (state.load() > 0)) return 3;
        std::cout << state.load() << std::endl;
    }
    return std::cin.eof() ? 0 : 4;
}
