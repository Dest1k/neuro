// SPDX-License-Identifier: MIT
void check_hot(const fs::path& root, const Job& input) {
    auto other = input;
    other.header[0] ^= 1;
    std::array<MinerPlan, 5> reference{};
    std::array<std::string, 5> images{};
    for (bool stage : {false, true}) {
        const auto live = root / (stage ? "hot-staged" : "hot-control");
        fs::copy_file(root / "initial", live);
        matches = fallbacks = 0;
        {
            MinerLedger ledger(live, scope);
            const auto open = [&](const Job& job, unsigned id, bool predict) {
                predict_next = stage && predict;
                const auto p = ledger.claim(job, true, false);
                predict_next = false;
                require(p.index == 0 && p.series == id, "hot series order");
                const auto bytes = checkpoint(live);
                if (stage) {
                    require(same_plan(p, reference.at(id - 1)), "hot seed divergence");
                    require(bytes == images.at(id - 1), "hot checkpoint divergence");
                } else {
                    reference.at(id - 1) = p;
                    images.at(id - 1) = bytes;
                }
                return p;
            };
            const auto a = open(input, 1, false);
            misses(ledger, a.series, 0, 5);
            const auto b = open(other, 2, true);
            misses(ledger, b.series, 0, 64);
            const auto b2 = open(other, 3, false);
            require(matches == (stage ? 1u : 0u) && !fallbacks, "B forecast missed");
            misses(ledger, b2.series, 0, 1);
            require(same_plan(ledger.claim(input, true, false), a, 5), "hot A prefix lost");
            misses(ledger, a.series, 5, 64);
            const auto a2 = open(input, 4, true);
            misses(ledger, a2.series, 0, 64);
            const auto a3 = open(input, 5, false);
            require(matches == (stage ? 2u : 0u) && !fallbacks, "A forecast missed");
            misses(ledger, a3.series, 0, 3);
            ledger.lose_connection(input.connection);
        }
        MinerLedger clean(live, scope);
        require(same_plan(clean.claim(input), reference[4], 3), "clean hot A");
        require(same_plan(clean.claim(other), reference[2], 1), "clean hot B");
    }
}

// A fully reserved series can still own a result after computation has ended.
void check_unresolved(const fs::path& root, const Job& input) {
    std::string unexpected;
    for (const std::string phase : {"running", "found", "intent", "uncertain"}) {
        const auto path = root / ("pending-" + phase);
        fs::copy_file(root / "initial", path);
        matches = fallbacks = 0;
        MinerLedger ledger(path, scope);
        const auto p = ledger.claim(input, true, false);
        misses(ledger, p.series, 0, 63);
        ledger.reserve_attempt(p.series, 63, true);
        if (phase != "running") ledger.finish(p.series, 63, AttemptOutcome::found);
        if (phase == "intent" || phase == "uncertain")
            ledger.intent(p.series, 63, input.connection, 1);
        if (phase == "uncertain") ledger.uncertain(p.series, 63);

        predict_next = true;
        const auto next = ledger.claim(input, true, false);
        predict_next = false;
        require(next.series == 2 && next.index == 0 && next.seed != p.seed, "new series blocked");
        // Force publication of the exact prefix. Any forecast would now be
        // consumed, even if its contents did not match the final checkpoint.
        ledger.lose_connection(input.connection);
        if (matches || fallbacks) unexpected += " " + phase;
    }
    require(unexpected.empty(), "forecast with unresolved sibling:" + unexpected);
}
