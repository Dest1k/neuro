// SPDX-License-Identifier: MIT
// Compare copying all A before gathering with gathering under the cache lock.
#include "neuro/pearl_input.hpp"

#include <algorithm>
#include <chrono>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <vector>

using namespace neuro;

int main() {
    pearl::Request request;
    request.header.resize(76);
    request.seed.resize(32);
    request.shape = {1536, 5120};
    request.narrow_deferred = request.defer_a_noise = true;
    std::cout << "attempt,copy_us,gather_us\n";
    for (unsigned step : {1u, 15u, 63u}) {
        request.attempt_index = step;
        pearl::prepare_zero_b(request);
        auto prepared = pearl::prepare_zero_b(request);
        if (!prepared.signal_a.empty() || prepared.mutation_rows.size() != step + 1)
            throw std::runtime_error("expected a cached signal for this attempt");
        fullk::Input in;
        in.shape = request.shape;
        in.signal_rows = prepared.mutation_rows;
        in.signal_attempt = prepared.signal_attempt;
        in.signal_stamp = prepared.signal_stamp;
        std::vector<long long> elapsed[2];
        for (int pair = 0; pair < 68; ++pair) {
            std::vector<std::int8_t> result[2];
            for (int position = 0; position < 2; ++position) {
                const int mode = (pair + position) % 2;
                auto& out = result[mode];
                std::vector<std::int8_t> signal;
                const auto start = std::chrono::steady_clock::now();
                if (mode) {
                    pearl::gather_cached_signal(in, out);
                } else {
                    pearl::copy_cached_signal(in.signal_stamp, in.signal_attempt, signal);
                    out.resize(in.signal_rows.size() * fullk::inner);
                    for (std::size_t i = 0; i < in.signal_rows.size(); ++i)
                        std::memcpy(out.data() + i * fullk::inner,
                                    signal.data() + in.signal_rows[i] * fullk::inner, fullk::inner);
                }
                const auto end = std::chrono::steady_clock::now();
                if (pair >= 4)
                    elapsed[mode].push_back(std::chrono::duration_cast<std::chrono::nanoseconds>(
                        end - start).count());
            }
            if (result[0] != result[1]) throw std::runtime_error("gather mismatch");
        }
        std::cout << step;
        for (auto& sample : elapsed) {
            std::sort(sample.begin(), sample.end());
            std::cout << ',' << (sample[31] + sample[32]) / 2000.0;
        }
        std::cout << '\n';
    }
}
