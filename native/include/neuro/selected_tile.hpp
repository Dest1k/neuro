// SPDX-License-Identifier: MIT
#pragma once

#include "neuro/fullk.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>

namespace neuro::fullk {

// Independent scalar check of the winning 8x16 tile. Each cell belongs to
// exactly one half of the 16x16 panel. The other half cannot affect its XOR.
inline std::array<std::uint32_t, milestones> selected_tile(const Input& panel, int half) {
    static_assert(hash_rows == 8 && hash_cols == 16);
    if (panel.shape.rows != 2 * hash_rows || panel.shape.cols != hash_cols)
        throw std::invalid_argument("selected tile requires a 16x16 panel");
    if (panel.device_fuse_a)
        throw std::invalid_argument("CPU selected tile requires host-fused A");
    constexpr std::size_t elements = 16 * inner;
    if (panel.a.size() != elements || panel.bt.size() != elements)
        throw std::invalid_argument("full-K input lengths do not match shape");
    if (half != 0 && half != 1)
        throw std::invalid_argument("selected-tile half must be 0 or 1");

    std::array<std::uint32_t, milestones> words{};
    const int first_row = half * hash_rows;
    for (int row = first_row; row < first_row + hash_rows; ++row) {
        const std::size_t a_start = static_cast<std::size_t>(row) * inner;
        for (int col = 0; col < hash_cols; ++col) {
            const std::size_t bt_start = static_cast<std::size_t>(col) * inner;
            std::int64_t cumulative = 0;
            for (int milestone = 0; milestone < milestones; ++milestone) {
                const int end = (milestone + 1) * rank;
                for (int k = milestone * rank; k < end; ++k) {
                    cumulative += static_cast<std::int64_t>(panel.a[a_start + k]) *
                                  static_cast<std::int64_t>(panel.bt[bt_start + k]);
                }
                if (cumulative < std::numeric_limits<std::int32_t>::min() ||
                    cumulative > std::numeric_limits<std::int32_t>::max())
                    throw std::overflow_error("full-K selected-tile accumulator exceeds INT32");
                words[static_cast<std::size_t>(milestone)] ^=
                    static_cast<std::uint32_t>(static_cast<std::int32_t>(cumulative));
            }
        }
    }
    return words;
}

}  // namespace neuro::fullk
