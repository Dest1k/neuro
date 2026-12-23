// SPDX-License-Identifier: MIT
#define main pending167_unused_engine_suite
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

namespace {
using namespace neuro;
using namespace neuro::host;

void check_journal(const fs::path& path, int next, int uncertain) {
    const auto copy = fs::path(path.string() + ".image");
    fs::copy_file(path, copy, fs::copy_options::overwrite_existing);
    MinerLedger image(copy, "pending167");
    const auto report = image.report_json();
    require(report_field(report, "pending167", "next") == next
            && report_field(report, "pending167", "uncertain") == uncertain,
            "mixed pending journal changed its prefix or certainty: " + report);
}

} // namespace

int main() {
    try {
        TemporaryDirectory dir;
        const auto notification = notify("pending167", easy_target());
        const auto path = dir.root / "mixed.ledger";
        {
            ScriptPool pool;
            pool.push(notification);
            pool.hold_idle(true);
            Coordinator coordinator;
            MinerLedger ledger(path, "pending167");
            auto opt = options();
            opt.defer_a_noise = opt.reserve_group = true;
            opt.max_attempts = opt.result_queue_cap = 3;
            opt.ack_timeout_ms = 20000;
            std::atomic<bool> stop{false};
            EngineStats stats;
            opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                                 const std::function<void()>&) {
                require(count == 3, "mixed batch width changed");
                for (std::uint32_t i = 0; i < count; ++i)
                    require(next() != nullptr, "mixed batch panel missing");
                return std::vector<int>{0, -1, 0};
            };
            std::thread worker([&] { run_miner(coordinator, ledger, pool, deferred_hit, opt, stop, stats); });
            StopJoin join{stop, worker};
            require(wait_until([&] { return stats.submits == 2; }, 15000),
                    "two mixed winners were not submitted");
            require(stats.attempts == 3 && stats.found == 2 && stats.misses == 1
                    && pool.count_method("mining.submit") == 2
                    && pool.submit_has("\"id\":2,") && pool.submit_has("\"id\":3,"),
                    "mixed batch or intent ids changed");
            check_journal(path, 3, 2);
            stop.store(true);
            pool.hold_idle(false);
            pool.push("{\"id\":2,\"result\":true}");
            pool.wake_receive();
            if (!wait_until([&] { return stats.accepted == 1; }, 5000))
                throw std::runtime_error("late response was not accepted after stop: "
                        + stats.last_error + " submits=" + std::to_string(stats.submits.load())
                        + " unknown=" + std::to_string(stats.unknown.load())
                        + " connections=" + std::to_string(stats.connections.load())
                        + " report=" + ledger.report_json());
            pool.fail_once();
            require(wait_until([&] { return stats.unknown == 1; }, 5000),
                    "second intent did not become unknown after channel loss");
            worker.join();
            require(!stats.fatal && stats.submits == 2 && stats.accepted == 1
                    && stats.unknown == 1 && pool.count_method("mining.submit") == 2
                    && ledger.healthy(), "late accept and unknown were not settled once");
            check_journal(path, 3, 1);
        }
        {
            ScriptPool pool;
            pool.push(notification);
            Coordinator coordinator;
            MinerLedger ledger(path, "pending167");
            auto opt = options();
            opt.max_attempts = 6;
            std::atomic<bool> stop{false};
            EngineStats stats;
            int calls = 0;
            const auto compute = [&](const fullk::Input& input) {
                if (++calls == 3) stop.store(true);
                return miss_result(input);
            };
            std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
            StopJoin join{stop, worker};
            require(wait_until([&] { return stats.attempts >= 3; }, 15000),
                    "restart did not continue after the mixed prefix");
            stop.store(true);
            worker.join();
            require(pool.count_method("mining.submit") == 0 && stats.accepted == 0
                    && stats.unknown == 0, "restart resent or accepted an old intent");
        }
        check_journal(path, 6, 1);
        std::cout << "PENDING167 PASS two hits+miss, late accept plus unknown, preserved intent and no resend on restart\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "PENDING167: " << error.what() << '\n';
        return 1;
    }
}
