// SPDX-License-Identifier: MIT
// Opt-in CPU comparison with the real worker and in-process scripted pool.
#define main miner_engine_reference_main
#include "miner_engine_test.cpp"
#undef main
#include <iterator>

namespace neuro::host {
extern bool predict_next;
#ifdef STAGEFLOW31
extern bool defer_next;
extern unsigned claim_starts, miss_starts;
#endif
extern unsigned matches, fallbacks;
}

namespace {
#include "engine.inc"

std::string final_image(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    std::string bytes{std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
    require(!bytes.empty() && !input.bad() && bytes.size() == fs::file_size(path), "bad checkpoint");
    return bytes;
}
}

#ifdef STAGEFLOW31
#include "flow.inc"
#endif

int main(int argc, char** argv) {
    try {
#ifdef STAGEFLOW31
        return flow_main(argc, argv);
#else
        const std::string order = argc == 2 ? argv[1] : "";
        require(order == "AB" || order == "BA", "expected AB or BA");
        TemporaryDirectory tmp;
        const auto initial = tmp.root / "initial";
        { MinerLedger ledger(initial, "stageengine27"); }

        // Configure only with all worker threads joined. Each process owns
        // exactly one active ledger. All modes see the same root and sequence.
        const auto run = [&](const std::string& name, bool staged) {
            const auto path = tmp.root / name;
            fs::copy_file(initial, path);
            predict_next = staged;
            matches = fallbacks = 0;
            const auto ns = engine_run(path);
            predict_next = false;
            require(ns > 0, "non-positive worker interval");
            require(matches == (staged ? 8u : 0u), "wrong rollover count");
            require(fallbacks == (staged ? 1u : 0u), "clean close must supersede final forecast");
            require(!fs::exists(path.string() + ".stage18"), "staging file survived");
            return ns;
        };
        run("warm-A", false);
        run("warm-B", true);
        long long a = 0, b = 0;
        for (char mode : order) {
            if (mode == 'A') a = run("A", false);
            else b = run("B", true);
        }
        require(final_image(tmp.root / "A") == final_image(tmp.root / "B"), "journal mismatch");
        std::cout << order << ',' << a << ',' << b << '\n';
        return 0;
#endif
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
