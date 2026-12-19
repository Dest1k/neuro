// SPDX-License-Identifier: MIT
#define main miner_ledger_reference_main
#include "miner_ledger_test.cpp"
#undef main

namespace neuro::host {
extern thread_local bool predict_next;
extern thread_local unsigned matches, fallbacks;
void exercise_stage(const std::filesystem::path&);
}

namespace {
using Clock = std::chrono::steady_clock;
constexpr unsigned rounds = 8;
constexpr char scope[] = "stagefile18";
using Plans = std::array<MinerPlan, rounds * 64>;

#ifdef STAGEPREP24
#include "stageprep24.inc"
#else
auto run(const fs::path& path, const Job& input, bool stage, Plans& plans) {
    MinerLedger ledger(path, scope);
    matches = fallbacks = 0;
    const auto start = Clock::now();
    for (unsigned i = 0; i < plans.size(); ++i) {
        predict_next = stage && i < plans.size() - 64;
        const auto p = ledger.claim(input, true, false);
        ledger.reserve_attempt(p.series, p.index, true);
        ledger.finish(p.series, p.index, AttemptOutcome::miss);
        plans[i] = p;
    }
    const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start);
    require(matches == (stage ? rounds - 1 : 0) && !fallbacks, "unexpected forecast count");
    return elapsed.count();
}
#endif

void recovery(const fs::path& root, const Job& input, const Plans& plans) {
    const auto live = root / "writer";
    fs::copy_file(root / "initial", live);
    {
        MinerLedger ledger(live, scope);
        matches = fallbacks = 0;
        predict_next = true;
        for (unsigned i = 0; i < 65; ++i) {
            const auto p = ledger.claim(input, true, false);
            require(same_plan(p, plans[i], i % 64), "recovery plan diverged");
            ledger.reserve_attempt(p.series, p.index, true);
            if (!i) fs::copy_file(live, root / "before");
            if (i == 64) fs::copy_file(live, root / "after");
            ledger.finish(p.series, p.index, AttemptOutcome::miss);
        }
        predict_next = false;
        ledger.lose_connection(input.connection);
        require(matches == 1 && fallbacks == 1, "clean close must supersede prediction");
    }
    const auto abandoned = root / "before.stage18";
    fs::copy_file(root / "after", abandoned);  // A valid but uncommitted future image.
    MinerLedger before(root / "before", scope), after(root / "after", scope), clean(live, scope);
    require(!fs::exists(abandoned), "abandoned stage survived recovery");
    matches = fallbacks = 0;
    for (unsigned i = 64; i <= 128; ++i) {
        predict_next = i < 128;
        const auto p = before.claim(input, true, false);
        require(same_plan(p, plans[i], i % 64), "speculation advanced checkpoint");
        before.reserve_attempt(p.series, p.index, true);
        before.finish(p.series, p.index, AttemptOutcome::miss);
    }
    require(matches == 1 && !fallbacks, "staging did not resume after recovery");
    require(same_plan(after.claim(input), plans[128]), "publication skipped extra work");
    require(same_plan(clean.claim(input), plans[65], 1), "clean close lost prefix");
}

#include "switch.inc"
#include "hot-case.inc"
}

int main(int argc, char** argv) {
    try {
        const std::string order = argc == 2 ? argv[1] : "";
        require(order == "AB" || order == "BA", "expected AB or BA");
        TemporaryDirectory tmp;
        auto input = job();
#ifdef STAGEPREP24
        input.shape = {1536, 5120};
#endif
        {
            MinerLedger init(tmp.root / "initial", scope);
            input.connection = init.next_connection();
        }
#ifdef STAGEPREP24
        // Warm both paths on private copies. Preserve the same cache history for AB and BA.
        Plans warm{};
        for (char mode : std::string("AB")) {
            const auto path = tmp.root / ("warm-" + std::string(1, mode));
            fs::copy_file(tmp.root / "initial", path);
            (void)run(path, input, mode == 'B', warm);
        }
#endif
        Plans a{}, b{};
        long long time_a = 0, time_b = 0;
        for (char mode : order) {
            const auto path = tmp.root / std::string(1, mode);
            fs::copy_file(tmp.root / "initial", path);
            if (mode == 'A') time_a = run(path, input, false, a);
            else time_b = run(path, input, true, b);
        }
        for (unsigned i = 0; i < a.size(); ++i) {
            require(a[i].series == i / 64 + 1 && a[i].index == i % 64, "baseline position");
            require(same_plan(b[i], a[i], i % 64), "staged result diverged");
        }
        recovery(tmp.root, input, a);
        check_switch(tmp.root, input);
        check_hot(tmp.root, input);
        check_unresolved(tmp.root, input);
        fs::create_directory(tmp.root / "cases");
        exercise_stage(tmp.root / "cases");
        std::cout << order << ',' << time_a << ',' << time_b << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
