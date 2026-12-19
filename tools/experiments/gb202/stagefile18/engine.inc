// SPDX-License-Identifier: MIT
long long engine_run(const fs::path& path) {
    const auto notification = notify("stageengine27", miss_target());
    const auto signal = fs::path(path.string() + ".signal");
    ScriptPool pool;
    pool.push(notification);
    Coordinator coordinator;
    MinerLedger ledger(path, "stageengine27");
    EngineStats stats;
    auto opt = options();
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    constexpr unsigned count = 8 * 64 + 1;
    opt.max_attempts = count;
    InferenceGate gate(signal, stats.inference_duty);
    opt.gate = &gate;
    std::atomic<bool> stop{false};
    unsigned calls = 0;
    std::chrono::steady_clock::time_point first_entry{}, last_entry{};
    Compute one = [&](const neuro::fullk::Input& input) {
        const auto entry = std::chrono::steady_clock::now();
        if (calls == 0) first_entry = entry;
        if (calls == count - 1) last_entry = entry;
        const auto expected = calls % 64;
        if (stats.inference_duty != 1000 || input.signal_attempt != expected ||
            input.signal_rows.size() != static_cast<std::size_t>(expected) + 1)
            throw std::runtime_error("stageengine27 wrong signal position");
        ++calls;
        return miss_result(input);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, one, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stats.jobs > 0; }, 5000), "stageengine27 missing job");
    require(stats.attempts == 0, "stageengine27 work before initial grant");
    const auto grant = std::chrono::steady_clock::now();
    publish_permit(signal, 1, 1000);
    // Let run_miner finish its final attempt and account for it before stopping.
    // Abort the comparison if this single grant expires. Never renew a lost grant.
    require(wait_until([&] { return stats.attempts >= count || stats.fatal; }, 500),
            "stageengine27 did not complete on a single grant");
    stop.store(true);
    worker.join();
    require(!stats.fatal && !stats.errors, "stageengine27 engine error");
    require(calls == count && stats.attempts == count && stats.misses == count,
            "stageengine27 wrong attempt accounting");
    require(first_entry >= grant && last_entry > first_entry &&
                last_entry - grant < std::chrono::milliseconds(350),
            "stageengine27 grant expired during measurement");
    require(stats.jobs == 1 && stats.connections == 1 && !stats.cancelled &&
                !stats.submits && !stats.found, "stageengine27 unexpected work or reconnect");
    require(stats.tiles == std::uint64_t(count) * neuro::fullk::tile_count(opt.shape),
            "stageengine27 wrong tile accounting");
    auto job = parse_message(notification).job;
    job.shape = opt.shape;
    const auto stopped = fs::path(path.string() + ".stopped");
    fs::copy_file(path, stopped);
    const auto next = MinerLedger(stopped, "stageengine27").claim(job);
    require(next.series == 9 && next.index == 1,
            "stageengine27 lost the exact clean prefix");
    return std::chrono::duration_cast<std::chrono::nanoseconds>(last_entry - first_entry).count();
}
