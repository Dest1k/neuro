// SPDX-License-Identifier: MIT
// Include one frozen translation unit to exercise its private encoder, in memory.
#include "miner_ledger.cpp"
#include <iostream>

int main() {
    using namespace neuro::host;
    State s;
    s.scope = "sample";
    for (int i = 0; i != 3; ++i) {
        const auto hot = header_body(s);
        const auto cold = header_body(s, true);
        std::cout << i << " " << hot.size() << " " << cold.size() << "\n";
        Series next;
        next.job_id = "example";
        next.id = i + 1;
        s.open.push_back(next);
    }
}
