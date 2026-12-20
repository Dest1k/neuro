// SPDX-License-Identifier: MIT
#include "neuro/attempt_profile.hpp"
#include "neuro/mining_cuda.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <map>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using neuro::host::AttemptProfile;
using neuro::host::HostSubmission;
using Clock = AttemptProfile::Clock;

int checks = 0;
void require(bool condition, int line = __builtin_LINE()) {
    ++checks;
    if (!condition) throw std::runtime_error("hostmarks47 check line " + std::to_string(line));
}

// Compile the actual call site against a CPU stand-in with the real signature.
struct Dispatch {
    int calls{};
    bool sampled{};
    HostSubmission* issue{};
} observed;

neuro::fullk::Result dispatch(AttemptProfile& profile, bool timing) {
    neuro::fullk::Input input{};
    input.device_jackpot = true;
    struct { int device; } config{0};
#include "compute_one.inc"
}

template <typename T, std::size_t N>
std::int64_t elapsed(const std::array<T, N>& marks, std::size_t index) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(marks[index + 1] - marks[index]).count();
}

struct Expected {
    std::uint64_t count = 0;
    std::array<std::int64_t, 7> host{};
    std::array<std::int64_t, 4> issue{};
    std::int64_t read = 0;
    std::uint64_t gaps = 0;
    std::int64_t gap_ns = 0;
};

struct Actual : Expected {
    std::array<std::int64_t, 5> gpu{};
};

std::map<int, Actual> parse(const std::string& text, int& markers) {
    std::map<int, Actual> result;
    std::istringstream input(text);
    std::string line;
    while (std::getline(input, line)) {
        if (line == "NHOSTMARKS47 1") {
            require(markers == 0 && result.empty());
            ++markers;
            continue;
        }
        require(line.rfind("NSTEP2 ", 0) == 0);
        std::istringstream row(line);
        std::string tag;
        int key;
        Actual actual;
        row >> tag >> key >> actual.count;
        for (auto& value : actual.host) row >> value;
        row >> actual.gaps >> actual.gap_ns;
        for (auto& value : actual.gpu) row >> value;
        row >> actual.read;
        for (auto& value : actual.issue) row >> value;
        require(bool(row));
        row >> std::ws;
        require(row.eof());
        require(result.emplace(key, actual).second);
    }
    require(input.eof());
    return result;
}

void compare(const Expected& expected, const Actual& actual) {
    require(expected.count == actual.count);
    require(expected.host == actual.host);
    require(expected.issue == actual.issue);
    require(expected.read == actual.read);
    require(actual.read >= 0 && actual.read <= actual.host[AttemptProfile::ready]);
    const auto issued = std::accumulate(actual.issue.begin(), actual.issue.end(), std::int64_t{0});
    require(issued > 0 && issued <= actual.host[AttemptProfile::submitted]);
    require(expected.gaps == actual.gaps);
    require(expected.gap_ns == actual.gap_ns);
    require(std::all_of(actual.gpu.begin(), actual.gpu.end(), [](auto value) { return value == 0; }));
}

} // namespace

namespace neuro::host {

fullk::Result compute_cuda(const fullk::Input&, int, TranscriptDownload download,
                           CudaSample* sample, HostSubmission* issue) {
    require(download == TranscriptDownload::winner);
    ++observed.calls;
    observed.sampled = sample != nullptr;
    observed.issue = issue;
    if (issue) {
        issue->mark(HostSubmission::panel);
        issue->mark(HostSubmission::scan);
        issue->mark(HostSubmission::copy);
        issue->mark(HostSubmission::sync);
        issue->mark(HostSubmission::done);
    }
    return {};
}

} // namespace neuro::host

int main(int argc, char** argv) try {
    require(argc == 2);
    const std::string mode(argv[1]);
    require(mode == "T" || mode == "H");
    const bool host_only = mode == "H";
    static_assert(AttemptProfile::warmup == 256 && AttemptProfile::stride == 61);
    constexpr std::uint64_t total_attempts = 384;
    AttemptProfile profile;
    std::map<int, Expected> expected;
    std::vector<std::uint64_t> sample_attempts;
    int previous = -1;
    Clock::time_point previous_done{};

    // With timing off, even a stale sample bit must not request instrumentation.
    profile.sample = true;
    dispatch(profile, false);
    require(observed.calls == 1 && !observed.sampled && !observed.issue);
    for (std::uint64_t attempt = 0; attempt < total_attempts; ++attempt) {
        const bool rollover = attempt % 64 == 0;
        profile.mark(AttemptProfile::start);
        profile.mark(AttemptProfile::granted);
        profile.begin(rollover);
        profile.mark(AttemptProfile::ready);
        std::istringstream frame(std::to_string(attempt));
        const auto before_read = Clock::now();
        std::uint64_t sequence{};
        frame >> sequence;
        const auto read_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
            Clock::now() - before_read).count();
        require(frame && sequence == attempt);
        profile.read_ns = read_ns;
        profile.mark(AttemptProfile::submitted);
        observed = {};
        dispatch(profile, true);
        profile.mark(AttemptProfile::completed);
        profile.mark(AttemptProfile::verified);
        const bool sampled = !host_only && attempt >= 256 && (attempt - 256) % 61 == 0;
        require(profile.sample == sampled && observed.sampled == sampled);
        require(observed.calls == 1 && observed.issue == &profile.issue);
        if (observed.sampled) sample_attempts.push_back(attempt);
        const int group = (sampled ? 4 : 0) + (rollover ? 1 : 0);
        const auto issue_marks = profile.issue.marks;
        profile.record(false);

        if (attempt >= AttemptProfile::warmup) {
            auto& bucket = expected[group];
            ++bucket.count;
            for (std::size_t i = 0; i < bucket.host.size(); ++i)
                bucket.host[i] += elapsed(profile.stamps, i);
            for (std::size_t i = 0; i < bucket.issue.size(); ++i)
                bucket.issue[i] += elapsed(issue_marks, i);
            bucket.read += read_ns;
            if (previous != -1) {
                auto& prior = expected[previous];
                ++prior.gaps;
                prior.gap_ns += std::chrono::duration_cast<std::chrono::nanoseconds>(
                    profile.stamps[AttemptProfile::submitted] - previous_done).count();
            }
            previous = group;
            previous_done = profile.stamps[AttemptProfile::completed];
        }
    }

    require(profile.attempts == total_attempts);
    if (host_only) require(sample_attempts.empty());
    else require(sample_attempts == std::vector<std::uint64_t>({256, 317, 378}));

    std::ostringstream output;
    profile.write(output);
    int markers = 0;
    const auto actual = parse(output.str(), markers);
    require(markers == (host_only ? 1 : 0));
    require(actual.size() == expected.size());
    std::uint64_t accounted = 0;
    std::uint64_t gaps = 0;
    for (const auto& [key, expected_bucket] : expected) {
        const auto found = actual.find(key);
        require(found != actual.end());
        compare(expected_bucket, found->second);
        require(!host_only || (key & 4) == 0);
        accounted += found->second.count;
        gaps += found->second.gaps;
    }
    require(accounted == total_attempts - AttemptProfile::warmup);
    require(gaps == total_attempts - AttemptProfile::warmup - 1);

    if (host_only) {
        require(actual.size() == 2);
        require(actual.at(0).count == 126);
        require(actual.at(1).count == 2);
    } else {
        require(actual.size() == 4);
        require(actual.at(0).count == 124);
        require(actual.at(1).count == 1);
        require(actual.at(4).count == 2);
        require(actual.at(5).count == 1);
    }

    if (host_only) std::cout << output.str();
    std::cerr << (host_only ? "HOSTMARKS47 H" : "HOSTMARKS47 control") << " PASS " << checks
              << " checks, 384 attempts, 128 accounted, 127 gaps, " << sample_attempts.size()
              << " sample branches, " << actual.size() << " groups\n";
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
