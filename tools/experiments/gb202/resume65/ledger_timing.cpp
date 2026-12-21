// SPDX-License-Identifier: MIT
#include "neuro/miner_ledger.hpp"
#include "neuro/pearl_input.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>
#include <vector>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
using Clock = std::chrono::steady_clock;
constexpr char scope[] = "resume65-offline";
constexpr std::uint32_t limit = neuro::pearl::max_attempts;
static_assert(limit == 64);

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

struct Scratch {
    char name[64] = "/tmp/neuro-resume65-XXXXXX";
    Scratch() { check(::mkdtemp(name) != nullptr, "mkdtemp failed"); }
    Scratch(const Scratch&) = delete;
    Scratch& operator=(const Scratch&) = delete;
    ~Scratch() {
        std::error_code error;
        fs::remove_all(name, error);
    }
};

Job fixture() {
    Job job;
    job.job_id = "resume65-offline";
    job.shape = {1536, 5120};
    job.cert_version = 3;
    job.target[2] = 8;
    std::fill(job.header.begin(), job.header.end(), 42);
    return job;
}

std::vector<std::uint8_t> bytes(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    check(input.good(), "cannot read checkpoint");
    return {std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
}

struct Identity {
    std::uint64_t device;
    std::uint64_t inode;
};

Identity identity(const fs::path& path) {
    struct stat value {};
    check(::stat(path.c_str(), &value) == 0, "cannot stat checkpoint");
    return {value.st_dev, value.st_ino};
}

struct Sample {
    std::uint64_t ns = 0;
    bool replaced = false;
};

template<class F>
Sample measure(const fs::path& path, F&& action) {
    const auto before = identity(path);
    const auto begin = Clock::now();
    action();
    const auto end = Clock::now();
    const auto after = identity(path);
    return {static_cast<std::uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(end - begin).count()),
            before.device != after.device || before.inode != after.inode};
}

struct DualSample {
    Sample a;
    Sample b;
    bool b_first = false;
};

template<class A, class B>
DualSample measure_pair(const fs::path& pa, const fs::path& pb, A&& a, B&& b, bool reverse) {
    DualSample result;
    result.b_first = reverse;
    if (reverse) {
        result.b = measure(pb, b);
        result.a = measure(pa, a);
    } else {
        result.a = measure(pa, a);
        result.b = measure(pb, b);
    }
    check(result.a.replaced == result.b.replaced, "identical arms changed checkpoints differently");
    return result;
}

struct Stage {
    std::string name;
    DualSample sample;
};

struct Trial {
    std::vector<Stage> boundary;
    std::vector<Stage> covered;
    DualSample close;
    bool same_initial_bytes = false;
    bool same_final_bytes = false;
    std::uint32_t recovery_next = 0;
    unsigned consumed_refusals = 0;
};

void expect_rewrite(const Stage& stage, bool expected) {
    check(stage.sample.a.replaced == expected && stage.sample.b.replaced == expected,
          "unexpected checkpoint replacement pattern");
}

void reject_consumed(MinerLedger& ledger, std::uint64_t series, std::uint32_t index) {
    const auto before = ledger.report_json();
    try {
        ledger.reserve_attempt(series, index, true);
    } catch (const std::runtime_error& error) {
        check(error.what() == std::string("miner ledger: attempt is already consumed, skipped or exhausted"),
              "wrong consumed-attempt refusal");
        check(ledger.healthy() && ledger.report_json() == before, "refusal changed ledger state");
        return;
    }
    throw std::runtime_error("cancelled or completed attempt was reused");
}

Trial run_trial(const fs::path& root, unsigned number) {
    const auto dir = root / std::to_string(number);
    check(fs::create_directory(dir), "cannot create trial directory");
    Job job = fixture();
    MinerPlan initial;
    const auto template_path = dir / "template";
    {
        MinerLedger ledger(template_path, scope);
        job.connection = ledger.next_connection();
        initial = ledger.claim(job, true, false);
        check(initial.index == 0, "dirty initial plan");
        for (std::uint32_t base = 0; base < 18; base += 2) {
            const auto plan = ledger.claim(job, true, false);
            check(plan.series == initial.series && plan.seed == initial.seed && plan.index == base,
                  "prefix changed work identity");
            ledger.reserve_attempt(plan.series, base, true);
            ledger.reserve_attempt(plan.series, base + 1, true);
            if (base < 16) {
                ledger.finish(plan.series, base, AttemptOutcome::miss);
                ledger.finish(plan.series, base + 1, AttemptOutcome::miss);
            } else {
                ledger.finish(plan.series, base, AttemptOutcome::miss);
                ledger.finish(plan.series, base + 1, AttemptOutcome::cancelled);
            }
        }
        ledger.lose_connection(job.connection);
        check(ledger.healthy(), "template ledger failed");
    }
    const auto pa = dir / "a";
    const auto pb = dir / "b";
    check(fs::copy_file(template_path, pa) && fs::copy_file(template_path, pb),
          "cannot clone post-cancellation checkpoint");
    Trial trial;
    trial.same_initial_bytes = bytes(template_path) == bytes(pa) && bytes(template_path) == bytes(pb);
    check(trial.same_initial_bytes, "initial arms differ");
    {
        MinerLedger a(pa, scope);
        MinerLedger b(pb, scope);
        unsigned operation = 0;
        for (std::uint32_t base : {18u, 20u}) {
            auto& stages = base == 18 ? trial.boundary : trial.covered;
            MinerPlan plan_a, plan_b;
            const bool flip = (number + operation++) % 2;
            stages.push_back({"claim", measure_pair(pa, pb,
                [&] { plan_a = a.claim(job, true, false); },
                [&] { plan_b = b.claim(job, true, false); }, flip)});
            check(plan_a.series == initial.series && plan_b.series == initial.series &&
                  plan_a.seed == initial.seed && plan_b.seed == initial.seed &&
                  plan_a.index == base && plan_b.index == base, "paired claim changed work identity");

            stages.push_back({"reserve_first", measure_pair(pa, pb,
                [&] { a.reserve_attempt(initial.series, base, true); },
                [&] { b.reserve_attempt(initial.series, base, true); }, (number + operation++) % 2)});
            stages.push_back({"reserve_second", measure_pair(pa, pb,
                [&] { a.reserve_attempt(initial.series, base + 1, true); },
                [&] { b.reserve_attempt(initial.series, base + 1, true); }, (number + operation++) % 2)});
            stages.push_back({"finish_first", measure_pair(pa, pb,
                [&] { a.finish(initial.series, base, AttemptOutcome::miss); },
                [&] { b.finish(initial.series, base, AttemptOutcome::miss); }, (number + operation++) % 2)});
            stages.push_back({"finish_second", measure_pair(pa, pb,
                [&] { a.finish(initial.series, base + 1, AttemptOutcome::miss); },
                [&] { b.finish(initial.series, base + 1, AttemptOutcome::miss); }, (number + operation++) % 2)});
        }
        for (const auto& stage : trial.boundary)
            expect_rewrite(stage, stage.name == "reserve_first");
        for (const auto& stage : trial.covered)
            expect_rewrite(stage, false);
        trial.close = measure_pair(pa, pb,
            [&] { a.lose_connection(job.connection); },
            [&] { b.lose_connection(job.connection); }, number % 2);
        check(trial.close.a.replaced && trial.close.b.replaced, "exact prefix was not persisted");
        check(a.healthy() && b.healthy(), "paired ledger failed");
    }
    trial.same_final_bytes = bytes(pa) == bytes(pb);
    check(trial.same_final_bytes, "identical operations produced different checkpoints");

    for (const auto& path : {pa, pb}) {
        MinerLedger recovered(path, scope);
        const auto plan = recovered.claim(job, true, false);
        check(plan.series == initial.series && plan.seed == initial.seed && plan.index == 22,
              "recovery did not retain the exact consumed prefix");
        trial.recovery_next = plan.index;
        reject_consumed(recovered, initial.series, 17);
        reject_consumed(recovered, initial.series, 18);
        reject_consumed(recovered, initial.series, 19);
        trial.consumed_refusals += 3;
    }
    return trial;
}

void emit_sample(const DualSample& sample) {
    std::cout << "{\"a\":{\"ns\":" << sample.a.ns << ",\"replaced\":" << sample.a.replaced
              << "},\"b\":{\"ns\":" << sample.b.ns << ",\"replaced\":" << sample.b.replaced
              << "},\"b_first\":" << sample.b_first << '}';
}

void emit_stages(const std::vector<Stage>& stages) {
    std::cout << '[';
    for (std::size_t i = 0; i < stages.size(); ++i) {
        if (i) std::cout << ',';
        std::cout << "{\"name\":\"" << stages[i].name << "\",\"sample\":";
        emit_sample(stages[i].sample);
        std::cout << '}';
    }
    std::cout << ']';
}
}

int main(int argc, char** argv) {
    try {
        check(argc == 3 && std::string(argv[1]) == "--trials", "usage: resume65_ledger --trials N");
        const auto text = std::string(argv[2]);
        check(!text.empty() && std::all_of(text.begin(), text.end(), ::isdigit), "invalid trial count");
        const auto parsed = std::stoul(text);
        check(parsed >= 2 && parsed <= 64, "trial count must be between 2 and 64");
        umask(0077);
        Scratch scratch;
        const fs::path root(scratch.name);
        (void)run_trial(root, 0);
        std::vector<Trial> trials;
        for (unsigned i = 1; i <= parsed; ++i)
            trials.push_back(run_trial(root, i));
        std::cout << std::boolalpha
                  << "{\"schema\":\"neuro.resume65.v1\",\"status\":\"PASS\",\"trials\":" << parsed
                  << ",\"gpu_execution_observed\":false,\"runs\":[";
        for (std::size_t i = 0; i < trials.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << "{\"index\":" << i + 1 << ",\"boundary\":";
            emit_stages(trials[i].boundary);
            std::cout << ",\"covered\":";
            emit_stages(trials[i].covered);
            std::cout << ",\"close\":";
            emit_sample(trials[i].close);
            std::cout << ",\"same_initial_bytes\":" << trials[i].same_initial_bytes
                      << ",\"same_final_bytes\":" << trials[i].same_final_bytes
                      << ",\"recovery_next\":" << trials[i].recovery_next
                      << ",\"consumed_refusals\":" << trials[i].consumed_refusals << '}';
        }
        std::cout << "]}" << std::endl;
        return std::cout ? 0 : 2;
    } catch (const std::exception& error) {
        std::cerr << "resume65: " << error.what() << '\n';
        return 2;
    }
}
