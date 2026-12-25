// SPDX-License-Identifier: MIT
// CPU-only counterexample: missing permit currently triggers reclaim without trim.
#include "neuro/inference_gate.hpp"

#include <atomic>
#include <iostream>
#include <stdexcept>

namespace {
std::atomic<int> state{-1};
int reclaim_calls = 0;
void reclaim() { ++reclaim_calls; }
}

int main() {
    neuro::host::InferenceGate gate{{}, state, reclaim};
    gate.service_control();
    gate.service_control();
    if (reclaim_calls != 1) {
        throw std::runtime_error("counterexample did not reproduce exactly one reclaim");
    }
    std::cout << "missing permit caused reclaim without explicit trim: 1\n";
    return 0;
}
