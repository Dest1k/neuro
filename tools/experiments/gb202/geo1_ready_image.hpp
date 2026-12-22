// SPDX-License-Identifier: MIT
#pragma once

// Shared only by the two offline, four-reservation GEO1 journal checks.
#include "neuro/miner_ledger.hpp"

#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <string>

namespace neuro::host::geo1 {
namespace fs = std::filesystem;

// Count assertions only on one thread at a time, before or after a join.
inline std::size_t checks = 0;

struct Reservation {
    const char* name;
    bool grouped;
    bool window;
};
constexpr Reservation ordinary{"ordinary", false, false};

inline void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

inline void reject_repeat(MinerLedger& ledger, std::uint64_t series, std::uint32_t index,
                          bool grouped, bool retired) {
    try {
        ledger.reserve_attempt(series, index, grouped);
    } catch (const std::runtime_error& error) {
        const auto* expected = retired ? "miner ledger: unknown series"
                                       : "miner ledger: attempt is already consumed, skipped or exhausted";
        require(ledger.healthy() && std::strcmp(error.what(), expected) == 0,
                "unexpected reason for rejecting reservation");
        return;
    }
    throw std::runtime_error("repeated reservation accepted for index " + std::to_string(index));
}

struct Reader {
    const std::uint8_t* data;
    std::size_t size;
    std::size_t at = 0;
    std::uint8_t u8() {
        require(at < size, "truncated checkpoint");
        return data[at++];
    }
    std::uint32_t u32() {
        std::uint32_t value = 0;
        for (unsigned i = 0; i < 4; ++i) value |= std::uint32_t(u8()) << (8 * i);
        return value;
    }
    std::uint64_t u64() {
        std::uint64_t value = 0;
        for (unsigned i = 0; i < 8; ++i) value |= std::uint64_t(u8()) << (8 * i);
        return value;
    }
    void skip(std::size_t count) {
        require(count <= size - at, "truncated checkpoint field");
        at += count;
    }
};

struct Image {
    Seed seed{};
    std::uint64_t next_series = 0;
    std::size_t misses = 0;
    std::size_t running = 0;
    std::size_t interrupted = 0;
};

// This projection is specific to one fresh job, its first series and four reservations.
// The ledger itself verifies the checkpoint checksum when opening each copy.
inline Image read_image(const fs::path& path, int finished, Reservation coverage, bool reopened) {
    std::ifstream input(path, std::ios::binary);
    const std::string bytes{std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
    require(!input.bad() && bytes.size() == fs::file_size(path) && bytes.size() >= 44 &&
            std::memcmp(bytes.data(), "NMLEDG01", 8) == 0, "invalid synthetic ledger image");
    const auto* raw = reinterpret_cast<const std::uint8_t*>(bytes.data());
    std::uint32_t body_size = 0;
    for (unsigned i = 0; i < 4; ++i) body_size |= std::uint32_t(raw[8 + i]) << (8 * i);
    require(body_size == bytes.size() - 44, "checkpoint length differs");
    Reader reader{raw + 12, body_size};
    const bool folded = coverage.grouped && reopened;
    require(reader.u8() == (folded ? 4 : 1), "unexpected synthetic checkpoint tag");
    reader.skip(reader.u32());
    reader.skip(32 + 8);
    Image image;
    const auto next_id = reader.u64();
    require(reader.u32() == 1, "expected exactly one job");
    reader.skip(32);  // job fingerprint
    image.next_series = reader.u64();
    require(next_id == (coverage.window ? 9u : 2u) && image.next_series == next_id - 1,
            "global and per-job series counters disagree with reservation");
    const auto open = reader.u32();
    require(open == (coverage.grouped && reopened ? 0u : 1u), "incorrect open series count");
    if (open) {
        require(reader.u64() == 1 && reader.u64() == 0, "wrong series or job ordinal");
        reader.skip(32);  // fingerprint
        reader.skip(reader.u32());
        const auto seed_offset = reader.at;
        reader.skip(image.seed.size());
        std::memcpy(image.seed.data(), reader.data + seed_offset, image.seed.size());
        for (int index = 0; index < 64; ++index) {
            const auto reserved = reader.u8();
            const auto outcome = static_cast<AttemptOutcome>(reader.u8());
            require(reader.u8() == 0 && reader.u8() == 0 && reader.u8() == 0 &&
                    reader.u8() == 0 && reader.u64() == 0 && reader.u32() == 0,
                    "unexpected network state");
            require(reserved == (coverage.grouped || index < 4), "reserved prefix differs");
            if (!reserved) continue;
            const bool missed = !coverage.grouped && index < finished;
            const auto tail = reopened ? AttemptOutcome::interrupted : AttemptOutcome::running;
            const auto expected = missed ? AttemptOutcome::miss : tail;
            require(outcome == expected, "wrong outcome at index " + std::to_string(index));
            if (outcome == AttemptOutcome::miss) ++image.misses;
            if (outcome == AttemptOutcome::running) ++image.running;
            if (outcome == AttemptOutcome::interrupted) ++image.interrupted;
        }
    }
    if (folded) {
        require(reader.u32() == 0 && reader.u64() == 0 && reader.u64() == 0 &&
                reader.u64() == 0 && reader.u64() == 0 && reader.u64() == 0 &&
                reader.u64() == 64 && reader.u64() == 0, "wrong interrupted group totals");
    }
    require(reader.at == reader.size, "trailing bytes in checkpoint");
    return image;
}

} // namespace neuro::host::geo1
