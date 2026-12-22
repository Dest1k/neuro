// SPDX-License-Identifier: MIT
// Linux CPU fixture. Hold a simulated compact callback open until a real
// pipe command arrives. The native gate alone consumes and acknowledges it.
#include "neuro/inference_gate.hpp"
#include <iostream>
#include <poll.h>
#include <stdexcept>
#include <unistd.h>

static void pending() {
    pollfd input{STDIN_FILENO, POLLIN, 0};
    if (poll(&input, 1, 2000) != 1 || input.revents != POLLIN)
        throw std::runtime_error("missing test frame");
}

int main(int argc, char** argv) {
    if (argc != 2 && argc != 3) return 2;
    const int holds = argc == 3 ? std::stoi(argv[2]) : 1;
    if (holds < 1 || holds > 16) return 2;
    std::atomic<int> state{-2};
    std::atomic<std::uint64_t> tiles{0};
    neuro::host::InferenceGate gate({}, state, nullptr, &std::cout, STDIN_FILENO, &tiles, argv[1]);
    pending();
    if (gate.admit_prepared()) return 3;
    std::cerr << "ready\n";
    for (int i = 0; i < 2; ++i) {
        pending();
        if (!gate.admit_prepared() || state != 1000) return 4;
        const auto start = gate.begin_compute();
        std::cerr << "issued\n";
        if (!i) pending();
        gate.finish(start);
        tiles.fetch_add(61440);
        gate.confirm_attempt(true);
        if (!i && state != 0) return 5;
        if (!i) {
            for (int n = 1; n < holds; ++n) {
                pending();
                if (gate.admit_prepared() || state != 0) return 6;
            }
        }
    }
    return 0;
}
