// SPDX-License-Identifier: MIT
int flow_main(int argc, char** argv) {
    const std::string order = argc == 2 ? argv[1] : "";
    require(order.size() == 3, "expected a permutation of ABC");
    bool seen[3] = {false, false, false};
    for (char mode : order) {
        require(mode >= 'A' && mode <= 'C' && !seen[mode - 'A'],
                "expected a permutation of ABC");
        seen[mode - 'A'] = true;
    }

    TemporaryDirectory tmp;
    const auto initial = tmp.root / "initial";
    { MinerLedger ledger(initial, "stageengine27"); }

    const auto run = [&](const std::string& name, char mode) {
        const auto path = tmp.root / name;
        fs::copy_file(initial, path);
        const bool predicted = mode != 'A';
        neuro::host::predict_next = predicted;
        neuro::host::defer_next = mode == 'C';
        neuro::host::matches = neuro::host::fallbacks = 0;
        neuro::host::claim_starts = neuro::host::miss_starts = 0;
        const auto ns = engine_run(path);
        neuro::host::predict_next = false;
        neuro::host::defer_next = false;
        require(neuro::host::claim_starts == (mode == 'B' ? 9u : 0u) &&
                neuro::host::miss_starts == (mode == 'C' ? 9u : 0u),
                "forecast started at the wrong phase");
        require(ns > 0, "non-positive worker interval");
        require(neuro::host::matches == (predicted ? 8u : 0u),
                "wrong rollover count");
        require(neuro::host::fallbacks == (predicted ? 1u : 0u),
                "clean close must supersede final forecast");
        require(!fs::exists(path.string() + ".stage18"), "staging file survived");
        require(!fs::exists(path.string() + ".next"), "temporary journal survived");
        return ns;
    };

    run("warm-A", 'A');
    run("warm-B", 'B');
    run("warm-C", 'C');

    long long a = 0, b = 0, c = 0;
    for (char mode : order) {
        if (mode == 'A') a = run("A", 'A');
        else if (mode == 'B') b = run("B", 'B');
        else c = run("C", 'C');
    }

    const auto image = final_image(tmp.root / "A");
    const char* others[] = {"B", "C", "warm-A", "warm-B", "warm-C"};
    for (const char* name : others)
        require(image == final_image(tmp.root / name), "journal mismatch");
    std::cout << order << ',' << a << ',' << b << ',' << c << '\n';
    return 0;
}
