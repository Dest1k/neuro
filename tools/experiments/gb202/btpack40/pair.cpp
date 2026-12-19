// SPDX-License-Identifier: MIT
// Compare the two host bodies with identical input, including self-owned Bt.
#include "compact_layout.cuh"
#include <chrono>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace neuro {
namespace fullk { constexpr int inner = 4096; }
#include "uploads.inc"
namespace original {
#include "original.inc"
}
namespace blocked {
#include "blocked.inc"
}
using Bytes = std::vector<std::int8_t>;
using Clock = std::chrono::steady_clock;

// Decode each destination vector from its ordinal without calling bt_row/offset.
Bytes reference(const Bytes& data) {
    Bytes expected(data.size());
    for (std::size_t v = 0; v < data.size() / 16; ++v) {
        const auto slab = v / 512;
        const auto p = (slab / 64) * 128 + (v / 4) % 128;
        const auto row = (p / 64) * 64 + ((p / 2) % 4) * 16 + ((p / 8) % 8) * 2 + p % 2;
        const auto k = (slab % 64) * 64 + ((v % 4) ^ ((p / 2) % 4)) * 16;
        std::memcpy(expected.data() + v * 16, data.data() + row * fullk::inner + k, 16);
    }
    return expected;
}

void compare(int rows, bool alias, int pairs) {
    Bytes data(static_cast<std::size_t>(rows) * fullk::inner);
    std::uint32_t x = 1;
    for (auto& b : data) {
        x = x * 1664525u + 1013904223u;
        b = static_cast<std::int8_t>(x >> 24);
    }
    const auto expected = reference(data);
    auto run = [&](auto pack) {
        Uploads u;
        if (alias) u.bt_fallback = data;
        const auto* src = alias ? u.bt_fallback.data() : data.data();
        const auto start = Clock::now();
        pack(u, src, rows);
        const auto end = Clock::now();
        if (u.bt_fallback != expected) throw std::runtime_error("packed Bt mismatch");
        return std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
    };
    for (int i = -4; i < pairs; ++i) {
        const bool reversed = i % 2 != 0;
        const auto first = run(reversed ? blocked::pack_compact_bt : original::pack_compact_bt);
        const auto second = run(reversed ? original::pack_compact_bt : blocked::pack_compact_bt);
        if (i >= 0)
            std::cout << rows << ',' << alias << ',' << i << ',' << (reversed ? "BA" : "AB")
                      << ',' << (reversed ? second : first) << ',' << (reversed ? first : second) << '\n';
    }
}
} // namespace neuro

int main() {
    std::cout << "rows,alias,pair,order,original_ns,blocked_ns\n";
    for (int rows : {128, 256, 5120, 6016})
        for (bool alias : {false, true}) neuro::compare(rows, alias, rows < 5120 ? 0 : 48);
}
