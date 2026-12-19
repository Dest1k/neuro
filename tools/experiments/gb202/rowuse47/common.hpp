// SPDX-License-Identifier: MIT
#pragma once
#ifdef NEURO_ROWUSE47
#include "pearl_input.cpp"
#else
#include "neuro/pearl_input.hpp"
#endif
#include <iostream>
#include <stdexcept>

namespace rowuse {
using namespace neuro::pearl;
using Buffer = std::vector<std::int8_t>;
constexpr int rows = 1536, cols = 5120, width = neuro::fullk::inner;
constexpr std::uint64_t ticket = 37;
inline Request initial(int series) {
    Request r;
    r.shape = {rows, cols};
    r.defer_a_noise = r.narrow_deferred = true;
    r.header.assign(header_bytes, 42);
    r.seed.assign(attempt_seed_bytes, 0);
    r.seed[0] = static_cast<std::uint8_t>(series);
    return r;
}
inline void check(bool valid) {
    if (!valid) throw std::runtime_error("rowuse47 mismatch");
}
}
