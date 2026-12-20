// SPDX-License-Identifier: MIT
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

// Standalone CPU oracle for the packed noisy-A apply. It is intentionally not
// part of any T -> C readiness condition and does not use CUDA or layout helpers.
namespace roworacle93_detail {

inline constexpr std::uint32_t kRows = 1536u;
inline constexpr std::uint32_t kInner = 4096u;
inline constexpr std::uint32_t kRank = 128u;
inline constexpr std::uint32_t kSignalSlots = 64u;
inline constexpr std::uint32_t kPairsBytes = kInner * 2u;
inline constexpr std::uint32_t kSignalBytes = kSignalSlots * kInner;
inline constexpr std::uint32_t kUniformBytes = kRows * kRank;
inline constexpr std::uint32_t kNoisyBytes = kRows * kInner;

// Packed noisy A has 12 groups of 128 physical rows. Each group contains 64
// K64 slabs of 8192 bytes; each slab is 128 physical rows of 64 bytes. The
// physical row's low six bits swap their two three-bit fields relative to the
// logical row, and the low six column bits are XOR-swizzled by physical row
// bits 1..2. These are inverse mappings, not calls to compact_layout.
struct DecodedByte {
    std::uint32_t logical_row;
    std::uint32_t logical_column;
    std::uint32_t physical_row;
};

inline constexpr DecodedByte decode_physical(std::uint32_t physical) noexcept {
    const std::uint32_t group = physical >> 19;  // 128 * 4096 bytes per group
    const std::uint32_t in_group = physical & ((1u << 19) - 1u);
    const std::uint32_t slab = in_group >> 13;   // 128 * 64 bytes per K64 slab
    const std::uint32_t in_slab = in_group & ((1u << 13) - 1u);
    const std::uint32_t row_in_group = in_slab >> 6;
    const std::uint32_t stored_low = in_slab & 63u;
    const std::uint32_t physical_row = group * 128u + row_in_group;
    const std::uint32_t logical_row =
        (physical_row & ~63u) |
        ((physical_row & 7u) << 3) |
        ((physical_row & 0x38u) >> 3);
    const std::uint32_t logical_column =
        slab * 64u + (stored_low ^ (((row_in_group >> 1) & 3u) << 4));
    return DecodedByte{logical_row, logical_column, physical_row};
}

}  // namespace roworacle93_detail

inline void check_packed93(const std::vector<std::int8_t>& signal,
                           const std::vector<std::int8_t>& uniform,
                           const std::vector<std::int8_t>& pairs,
                           const std::vector<std::int8_t>& noisy,
                           const std::array<std::uint8_t, 1536>& slots,
                           int attempt) {
    namespace ro = roworacle93_detail;

    if (attempt < 1 || attempt > 63)
        throw std::runtime_error("ROWORACLE93: attempt " + std::to_string(attempt) +
                                 " is outside 1..63");
    if (signal.size() != ro::kSignalBytes)
        throw std::runtime_error("ROWORACLE93: signal has " +
                                 std::to_string(signal.size()) + " bytes, expected " +
                                 std::to_string(ro::kSignalBytes));
    if (uniform.size() != ro::kUniformBytes)
        throw std::runtime_error("ROWORACLE93: uniform has " +
                                 std::to_string(uniform.size()) + " bytes, expected " +
                                 std::to_string(ro::kUniformBytes));
    if (pairs.size() != ro::kPairsBytes)
        throw std::runtime_error("ROWORACLE93: pairs has " +
                                 std::to_string(pairs.size()) + " bytes, expected " +
                                 std::to_string(ro::kPairsBytes));
    if (noisy.size() != ro::kNoisyBytes)
        throw std::runtime_error("ROWORACLE93: noisy has " +
                                 std::to_string(noisy.size()) + " bytes, expected " +
                                 std::to_string(ro::kNoisyBytes));

    // Nonzero slots are unique and cannot address attempts after the current
    // one. A repeated logical row leaves an unreferenced old slot, hence gaps
    // are allowed and the latest non-contiguous set of slots is valid.
    std::uint64_t seen = 0;
    for (std::uint32_t row = 0; row < ro::kRows; ++row) {
        const std::uint32_t slot = slots[row];
        if (slot > static_cast<std::uint32_t>(attempt + 1))
            throw std::runtime_error("ROWORACLE93: slots[" + std::to_string(row) +
                                     "]=" + std::to_string(slot) +
                                     " exceeds current attempt slot " +
                                     std::to_string(attempt + 1));
        if (slot) {
            const std::uint64_t bit = std::uint64_t{1} << (slot - 1);
            if (seen & bit)
                throw std::runtime_error("ROWORACLE93: duplicate nonzero slot " +
                                         std::to_string(slot) + " at logical row " +
                                         std::to_string(row));
            seen |= bit;
        }
    }
    if ((seen & (std::uint64_t{1} << static_cast<std::uint32_t>(attempt))) == 0)
        throw std::runtime_error("ROWORACLE93: slots have no entry for the current "
                                 "attempt slot " + std::to_string(attempt + 1));

    for (std::size_t i = 0; i < uniform.size(); ++i)
        if (uniform[i] < -16 || uniform[i] > 47)
            throw std::runtime_error("ROWORACLE93: invalid uniform at row " +
                                     std::to_string(i / ro::kRank) + ", index " +
                                     std::to_string(i % ro::kRank) +
                                     " at attempt " + std::to_string(attempt));

    // pairs is 2 bytes per logical column: positive and negative uniform index.
    // The indices are unsigned bytes selecting one of the 128 uniform columns.
    for (std::uint32_t column = 0; column < ro::kInner; ++column) {
        const std::uint32_t positive =
            static_cast<std::uint8_t>(pairs[static_cast<std::size_t>(column) * 2u]);
        const std::uint32_t negative =
            static_cast<std::uint8_t>(pairs[static_cast<std::size_t>(column) * 2u + 1u]);
        if (positive >= ro::kRank)
            throw std::runtime_error("ROWORACLE93: pairs positive index " +
                                     std::to_string(positive) + " at column " +
                                     std::to_string(column) + " exceeds rank 127" +
                                     " at attempt " + std::to_string(attempt));
        if (negative >= ro::kRank)
            throw std::runtime_error("ROWORACLE93: pairs negative index " +
                                     std::to_string(negative) + " at column " +
                                     std::to_string(column) + " exceeds rank 127" +
                                     " at attempt " + std::to_string(attempt));
        if (positive == negative)
            throw std::runtime_error("ROWORACLE93: equal indices at column " +
                                     std::to_string(column) + " at attempt " +
                                     std::to_string(attempt));
    }

    // Walk the output in physical order. Every byte is decoded back to its
    // logical row and logical column; no expected 6 MiB array is allocated.
    for (std::uint32_t physical = 0; physical < ro::kNoisyBytes; ++physical) {
        const ro::DecodedByte address = ro::decode_physical(physical);
        const std::uint32_t row = address.logical_row;
        const std::uint32_t column = address.logical_column;
        const std::uint32_t slot = slots[row];

        std::int32_t signal_value = 0;
        if (slot)
            signal_value = static_cast<std::int32_t>(
                signal[(static_cast<std::size_t>(slot - 1) * ro::kInner) + column]);

        const std::size_t pair_base = static_cast<std::size_t>(column) * 2u;
        const std::uint32_t positive =
            static_cast<std::uint8_t>(pairs[pair_base]);
        const std::uint32_t negative =
            static_cast<std::uint8_t>(pairs[pair_base + 1u]);
        const std::int32_t positive_value = static_cast<std::int32_t>(
            uniform[static_cast<std::size_t>(row) * ro::kRank + positive]);
        const std::int32_t negative_value = static_cast<std::int32_t>(
            uniform[static_cast<std::size_t>(row) * ro::kRank + negative]);

        std::int32_t expected = signal_value + positive_value - negative_value;
        expected %= 256;
        if (expected < 0) expected += 256;

        const std::uint32_t actual =
            static_cast<std::uint8_t>(noisy[physical]);
        if (actual != static_cast<std::uint32_t>(expected)) {
            throw std::runtime_error(
                "ROWORACLE93: noisy mismatch at attempt " + std::to_string(attempt) +
                ", physical byte " +
                std::to_string(physical) + ", physical row " +
                std::to_string(address.physical_row) + ", logical row " +
                std::to_string(row) + ", column " + std::to_string(column) +
                ", slot " + std::to_string(slot) + ", positive index " +
                std::to_string(positive) + ", negative index " +
                std::to_string(negative) + ": expected " +
                std::to_string(expected) + " (mod 256), got " +
                std::to_string(actual));
        }
    }
}
