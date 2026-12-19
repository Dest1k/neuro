// SPDX-License-Identifier: MIT
void check_switch(const fs::path& root, const Job& input) {
    auto other = input;
    other.header[0] ^= 1;  // Same job_id, different work.
    predict_next = false;
    const auto fresh = [&](const char* name) {
        const auto path = root / name;
        fs::copy_file(root / "initial", path);
        return path;
    };

    // Derive both seed sequences without speculation or recovery. Series IDs
    // are global, but advancing A must never consume the next seed of B.
    const auto reference = [&](const Job& job, const char* name) {
        MinerLedger ledger(fresh(name), scope);
        const auto start = ledger.claim(job, true, false);
        misses(ledger, start.series, 0, 64);
        const auto next = ledger.claim(job, true, false);
        require(start.seed != next.seed, "seed did not advance");
        return std::array<Seed, 2>{start.seed, next.seed};
    };
    const auto a = reference(input, "seeds-a");
    const auto b = reference(other, "seeds-b");
    require(a[0] != b[0] && a[1] != b[1], "headers shared a seed");
    const auto expect = [](const MinerPlan& p, std::uint64_t id, const Seed& seed,
                           std::uint32_t index, const char* where) {
        require(p.series == id && p.seed == seed && p.index == index, where);
    };

    std::array<std::string, 3> baseline;
    for (bool stage : {false, true}) {
        const auto live = fresh(stage ? "switch-staged" : "switch-control");
        const auto snapshot = [&](unsigned i) {
            const auto bytes = checkpoint(live);
            if (stage) require(bytes == baseline.at(i), "switch checkpoint diverged");
            else baseline.at(i) = bytes;
            const auto path = fs::path(live.string() + "." + std::to_string(i));
            fs::copy_file(live, path);
            return path;
        };

        matches = fallbacks = 0;
        {
            MinerLedger ledger(live, scope);
            predict_next = stage;
            const auto first = ledger.claim(input, true, false);
            predict_next = false;
            expect(first, 1, a[0], 0, "A start");
            misses(ledger, first.series, 0, 5);
            require(!matches && !fallbacks, "prediction consumed before switch");

            const auto second = ledger.claim(other, true, false);
            expect(second, 2, b[0], 0, "B inherited A prediction");
            require(!matches && fallbacks == unsigned(stage), "wrong switch fallback");
            require(!fs::exists(live.string() + ".stage18"), "stale file after switch");
            {
                MinerLedger image(snapshot(0), scope);
                expect(image.claim(input), 1, a[0], 5, "switch lost A prefix");
                expect(image.claim(other), 3, b[1], 0, "B reservation not recovered");
            }

            misses(ledger, second.series, 0, 1);
            const auto resumed = ledger.claim(input, true, false);
            expect(resumed, 1, a[0], 5, "live A advanced");
            ledger.reserve_attempt(resumed.series, resumed.index, true);
            {
                MinerLedger image(snapshot(1), scope);
                expect(image.claim(other), 2, b[0], 1, "return lost B prefix");
                expect(image.claim(input), 3, a[1], 0, "A reservation not recovered");
            }
            ledger.finish(resumed.series, resumed.index, AttemptOutcome::miss);
            ledger.lose_connection(input.connection);
        }
        MinerLedger clean(snapshot(2), scope);
        expect(clean.claim(input), 1, a[0], 6, "clean A prefix");
        expect(clean.claim(other), 2, b[0], 1, "clean B prefix");
        require(!matches && fallbacks == unsigned(stage), "unexpected second prediction");
    }
}
