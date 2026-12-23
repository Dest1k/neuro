// SPDX-License-Identifier: MIT
#include "neuro/inference_gate.hpp"
#include <iostream>
#include <stdexcept>
#include <string>

using neuro::host::Heartbeat;

static void require(bool ok) {
    if (!ok) throw std::runtime_error("cached grant diverged from record replay");
}

int main() {
    int cases = 0;
    for (const auto duty : {0, 1, 500, 1000}) {
        for (const auto trim : {0, 1}) {
            if (duty && trim) continue;
            const auto frame = "NIF1 1000 2 " + std::to_string(duty) +
                               " " + std::to_string(trim) + "\n";
            for (const auto age : {0, 1, 173, 349}) {
                Heartbeat seed;
                const auto grant = seed.accept(frame, 1000 + age, 2000);
                require(grant.permille == duty && grant.release == bool(trim));
                require(seed.matches(1000, 2) && !seed.matches(1001, 2) &&
                        !seed.matches(1000, 3));
                const auto limit = 2350 - age;
                require(seed.expiry_ms() == limit);
                for (const int wall : {999, 1000, 1000 + age, 1349, 1350, 1351}) {
                    for (const int mono : {2000, limit - 1, limit, limit + 1}) {
                        auto ref = seed, cached = seed;
                        const bool valid = wall >= 1000 && wall < 1350 && mono < limit;
                        auto compare = [&](int w, int m) {
                            const auto a = ref.accept(frame, w, m);
                            const auto b = cached.recheck(w, m);
                            require(a.permille == b.permille && a.release == b.release);
                            require(b.permille == (valid ? duty : -1));
                            require(cached.expiry_ms() == limit && ref.expiry_ms() == limit);
                        };
                        compare(wall, mono);
                        // Even a synthetic reversal of both clocks cannot revive a lost grant.
                        compare(1000 + age, 2000);
                        ++cases;
                    }
                }
            }
        }
    }
    std::cout << cases << " clock and permission comparisons passed\n";
}
