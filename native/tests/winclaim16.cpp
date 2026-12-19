// SPDX-License-Identifier: MIT
// CPU-only. No solver, pool, GPU, or changes to the worker's admission rules.
#define main miner_ledger_reference_main
#include "miner_ledger_test.cpp"
#undef main

namespace {
using Clock = std::chrono::steady_clock;
using Ns = std::chrono::nanoseconds;
constexpr unsigned width = 64;
constexpr unsigned rounds = 16;
constexpr char scope[] = "winclaim16";

struct Sample {
    Ns first{}, rest{}, cycle{};
    std::array<MinerPlan, width> plans{};
};
using Run = std::array<Sample, rounds>;

void measure(const fs::path& path, const Job& input, bool window, Run& run) {
    MinerLedger ledger(path, scope);
    for (auto& sample : run) {
        const auto start = Clock::now();
        for (unsigned i = 0; i < width; ++i) {
            const auto t = Clock::now();
            const auto plan = ledger.claim(input, true, window);
            const auto elapsed = std::chrono::duration_cast<Ns>(Clock::now() - t);
            (i == 0 ? sample.first : sample.rest) += elapsed;
            ledger.reserve_attempt(plan.series, plan.index, true);
            ledger.finish(plan.series, plan.index, AttemptOutcome::miss);
            sample.plans[i] = plan;
        }
        sample.cycle = std::chrono::duration_cast<Ns>(Clock::now() - start);
    }
}

void check_runs(const Run& a, const Run& b) {
    std::set<Seed> seen;
    for (unsigned n = 0; n < rounds; ++n) {
        const auto& first = a[n].plans.front();
        require(first.series == n + 1 && seen.insert(first.seed).second, "unexpected series");
        for (unsigned i = 0; i < width; ++i) {
            require(same_plan(a[n].plans[i], first, i), "A skipped an index");
            require(same_plan(b[n].plans[i], first, i), "B diverged from A");
        }
    }
}

// Fork the on-disk state after reservation but before any work or finish.
// The interrupted copy must skip the covered range. A clean close must not.
void recovery(const fs::path& root, const Job& input, bool window, const Run& reference) {
    const auto path = root / (window ? "live-B" : "live-A");
    const auto image = root / (window ? "disk-B" : "disk-A");
    fs::copy_file(root / "initial", path);
    {
        MinerLedger ledger(path, scope);
        const auto p = ledger.claim(input, true, window);
        require(same_plan(p, reference.front().plans.front()), "different starting point");
        ledger.reserve_attempt(p.series, p.index, true);
        fs::copy_file(path, image);
        ledger.lose_connection(input.connection);
    }
    MinerLedger clean(path, scope);
    require(same_plan(clean.claim(input), reference[0].plans.front(), 1), "clean resume");
    MinerLedger interrupted(image, scope);
    const auto next = interrupted.claim(input);
    require(same_plan(next, reference[window ? 8 : 1].plans.front()), "wrong disk resume");
    rejects([&] { interrupted.reserve_attempt(reference[0].plans.front().series, 0, true); },
            "reusing a consumed reservation");
    std::cerr << (window ? 'B' : 'A') << " disk_skip=" << (next.series - 1) * width
              << " reserved=1 executed=0 clean_skip=1\n";
}
} // namespace

int main(int argc, char** argv) {
    try {
        const std::string order = argc == 2 ? argv[1] : "";
        require(order == "AB" || order == "BA", "use AB or BA");
        TemporaryDirectory dir;
        auto input = job();
        input.shape = {1536, 5120};
        const auto initial = dir.root / "initial";
        {
            MinerLedger ledger(initial, scope);
            input.connection = ledger.next_connection();
        }
        for (char arm : order) fs::copy_file(initial, dir.root / std::string(1, arm));
        Run a{}, b{};
        for (char arm : order)
            measure(dir.root / std::string(1, arm), input, arm == 'B', arm == 'B' ? b : a);
        check_runs(a, b);
        recovery(dir.root, input, false, a);
        recovery(dir.root, input, true, a);
        std::cout << "arm,series,first_claim_ns,remaining_claims_ns,cycle_ns\n";
        for (char arm : order) {
            const Run& run = arm == 'B' ? b : a;
            for (unsigned n = 0; n < rounds; ++n) {
                const auto& s = run[n];
                std::cout << arm << ',' << n + 1 << ',' << s.first.count() << ','
                          << s.rest.count() << ',' << s.cycle.count() << '\n';
            }
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL " << e.what() << '\n';
        return 1;
    }
}
