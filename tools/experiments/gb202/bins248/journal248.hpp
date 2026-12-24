// SPDX-License-Identifier: MIT
#pragma once
#include "stage_probe.hpp"
#include <cstdio>

namespace bins248 {
using profile212::Bin;
enum class Site : unsigned { claim, reserve, finish, other };

// The ledger methods and their persistence helpers run on the calling thread.
// Both the site and the rewrite flag unwind on early returns and exceptions.
template<class T>
struct Bind {
    T& value;
    const T saved;
    Bind(T& ref, T next) noexcept : value(ref), saved(ref) { value = next; }
    Bind(const Bind&) = delete;
    Bind& operator=(const Bind&) = delete;
    ~Bind() noexcept { value = saved; }
};

struct Row {
    Bin rewrite, file_sync, directory_sync, external_file_sync, external_directory_sync;
};

struct Journal {
    Site site = Site::other;
    bool inside = false;
    Row rows[4];

    Row& row() noexcept { return rows[static_cast<unsigned>(site)]; }

    void print(unsigned long long first, unsigned long long last,
               unsigned long long issued, unsigned long long tiles) const noexcept {
        std::fprintf(stdout, "NBINS248 %llu %llu %llu %llu", first, last, issued, tiles);
        const char* sites[] = {"claim", "reserve", "finish", "other"};
        for (unsigned i = 0; i < 4; ++i) {
            const auto emit = [&](const char* name, const Bin& b) {
                std::fprintf(stdout, " %s.%s=%llu,%llu,%llu,%d", sites[i], name,
                             static_cast<unsigned long long>(b.calls),
                             static_cast<unsigned long long>(b.total_ns),
                             static_cast<unsigned long long>(b.max_ns), int(b.overflow));
            };
            const auto& r = rows[i];
            emit("rewrite", r.rewrite);
            emit("file_sync", r.file_sync);
            emit("directory_sync", r.directory_sync);
            emit("external_file_sync", r.external_file_sync);
            emit("external_directory_sync", r.external_directory_sync);
        }
        std::fputc('\n', stdout);
    }
};

// Match profile212::Scope exactly. One start/end pair supplies both bins.
class Sample {
    using Clock = std::chrono::steady_clock;
    Bin& flat_;
    Bin& part_;
    Clock::time_point start_;
public:
    Sample(Bin& flat, Bin& part) noexcept
        : flat_(flat), part_(part), start_(Clock::now()) {}
    Sample(const Sample&) = delete;
    Sample& operator=(const Sample&) = delete;
    ~Sample() noexcept {
        const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
            Clock::now() - start_).count();
        const auto ns = elapsed > 0 ? static_cast<std::uint64_t>(elapsed) : std::uint64_t{0};
        flat_.add(ns);
        part_.add(ns);
    }
};
}  // namespace bins248
