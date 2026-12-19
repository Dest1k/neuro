// SPDX-License-Identifier: MIT
auto run(const fs::path& path, const Job& input, bool stage, Plans& plans) {
    MinerLedger ledger(path, scope);
    Coordinator coordinator;
    const auto ticket = coordinator.publish(input);
    matches = fallbacks = 0;
    std::uint32_t calls = 0;
    std::uint32_t opened = 0;
    const std::function<bool()> allow_launch = [] { return true; };
    const Compute compute = [&](const neuro::fullk::Input& panel) {
        if (panel.signal_attempt != calls % 64)
            throw std::runtime_error("wrong panel order");
        ++calls;
        neuro::fullk::Result miss;
        miss.jackpot_evaluated = true;
        miss.jackpot_hit = false;
        return miss;
    };
    const auto start = Clock::now();
    for (unsigned i = 0; i < plans.size(); ++i) {
        if (i && i % 64 == 0) {
            require(coordinator.series_complete(ticket),
                    "series incomplete before opening the next");
            coordinator.open_series(ticket);
            ++opened;
        }
        predict_next = stage && i < plans.size() - 64;
        const auto p = ledger.claim(input, true, false);
        if (p.index != i % 64) throw std::runtime_error("wrong reserved index");
        ledger.reserve_attempt(p.series, p.index, true);
        const auto result = coordinator.run_attempt(
            ticket, p.seed, p.index, compute, {}, true, allow_launch);
        if (calls != i + 1 || result.status != Status::miss)
            throw std::runtime_error("expected one prepared panel and a miss");
        ledger.finish(p.series, p.index, AttemptOutcome::miss);
        plans[i] = p;
    }
    const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start);
    require(opened == rounds - 1, "wrong number of series transitions");
    require(coordinator.series_complete(ticket), "last series did not complete");
    require(matches == (stage ? rounds - 1 : 0) && !fallbacks, "unexpected forecast count");
    return elapsed.count();
}
