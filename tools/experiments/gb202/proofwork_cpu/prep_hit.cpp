// SPDX-License-Identifier: MIT
// CPU only. Time reuse of the same prepared input after one cache fill.
#include "neuro/pearl_input.hpp"
#include <chrono>
#include <cstdio>
int main() {
    namespace p = neuro::pearl;
    using namespace std::chrono;
    p::Request r;
    r.shape = {1536, 5120};
    r.header.assign(p::header_bytes, 0x33);
    r.seed.assign(p::attempt_seed_bytes, 0x5a);
    r.defer_a_noise = r.narrow_deferred = true;
    const auto stamp = p::prepare_zero_b(r).noisy.bt_resident_stamp;
    int calls = 0;
    const auto start = steady_clock::now();
    for (int i = 0; i < 2048; ++i) {
        auto hit = p::prepare_zero_b(r, [&] { ++calls; });
        if (hit.noisy.bt_resident_stamp != stamp) return 1;
    }
    const auto elapsed = duration_cast<nanoseconds>(steady_clock::now() - start);
    if (calls != 4096) return 2;
    std::printf("%lld\n", static_cast<long long>(elapsed.count()));
}
