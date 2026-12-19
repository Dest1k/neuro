// SPDX-License-Identifier: MIT
// Compare just the row writes on matching private buffers. Each result is checked.
#include "neuro/pearl_input.hpp"
#include "cp_noise.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace neuro::pearl {
#include "row.inc"
}

int main() {
    using namespace neuro::pearl;
    using Clock = std::chrono::steady_clock;
    constexpr int width = neuro::fullk::inner;
    constexpr int panel = 1536 * width;
    Request r;
    r.shape = {1536, 5120};
    r.header.assign(header_bytes, 42);
    r.seed.assign(attempt_seed_bytes, 0);
    r.narrow_deferred = r.defer_a_noise = true;
    std::vector<std::int8_t> a(panel), b(panel), scratch(panel);
    std::cout << "series,attempt,direct_first,direct_ns,ready_ns\n";
    for (int s = 0; s < 40; ++s) {
        const auto ticket = static_cast<std::uint64_t>(s + 1);
        r.seed.front() = static_cast<std::uint8_t>(s);
        auto& direct = s % 2 ? a : b;
        auto& ready = s % 2 ? b : a;
        for (std::uint32_t i = 1; i < max_attempts; ++i) {
            RowForecast f;
            r.attempt_index = i-1;
            if (!f.prepare(r, 7, ticket, scratch)) throw std::runtime_error("forecast failed");
            r.attempt_index = i;
            int row = -1;
            Digest seed{};
            std::int64_t elapsed[2]{};
            const bool direct_first = (i + s) % 2 == 0;
            for (int pos = 0; pos < 2; ++pos) {
                const bool normal = direct_first == (pos == 0);
                const auto t = Clock::now();
                if (normal) {
                    seed = derive_row_seed(r.seed, i);
                    if (pearl_fill_random_a_row(seed.data(), attempt_seed_bytes, r.shape.rows,
                            width, direct.data(), &row) || row < 0 || row >= r.shape.rows)
                        throw std::runtime_error("direct failed");
                } else {
                    if (!row_forecast_matches(f, r, 7, ticket))
                        throw std::runtime_error("binding failed");
                    std::copy(f.row_bytes.begin(), f.row_bytes.end(), ready.begin() + f.row * width);
                }
                elapsed[normal ? 0 : 1] = std::chrono::duration_cast<std::chrono::nanoseconds>(
                    Clock::now() - t).count();
            }
            if (row != f.row || seed != f.row_seed ||
                !std::equal(f.row_bytes.begin(), f.row_bytes.end(), direct.begin() + row * width) ||
                !std::equal(f.row_bytes.begin(), f.row_bytes.end(), ready.begin() + row * width))
                throw std::runtime_error("row mismatch");
            if (s >= 4) std::cout << s-4 << ',' << i << ',' << direct_first << ','
                                  << elapsed[0] << ',' << elapsed[1] << '\n';
        }
        if (a != b) throw std::runtime_error("panel mismatch");
    }
    return std::cout.flush() ? 0 : 1;
}
