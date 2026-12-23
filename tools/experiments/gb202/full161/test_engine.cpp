// SPDX-License-Identifier: MIT
// Mixed batch through the real run_miner, adapted from fleet146/test_engine.cpp.
#define main full161_unused_engine_suite
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

namespace {
using namespace neuro;
using namespace neuro::host;
using namespace std::chrono;
const std::string generation(32, 'd');
constexpr char scope[] = "full161";

struct Control {
    int fd[2]{-1, -1};
    Control() { require(::pipe(fd) == 0, "control pipe"); }
    ~Control() {
        if (fd[0] >= 0) ::close(fd[0]);
        if (fd[1] >= 0) ::close(fd[1]);
    }
    void send(int seq, int duty) const {
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + " " + std::to_string(duty) + (seq == 1 ? " 1\n" : " 0\n");
        require(::write(fd[1], line.data(), line.size()) == static_cast<ssize_t>(line.size()),
                "control write failed");
    }
    void close_writer() {
        require(::close(fd[1]) == 0, "control close failed");
        fd[1] = -1;
    }
};

struct Events : std::stringbuf {
    std::atomic<int> flushed{0};
    int sync() override { ++flushed; return 0; }
};

struct Hit {
    int winner;
    fullk::Result selected;
};

Hit make_hit(Coordinator& reference, const Job& value, const Seed& seed) {
    fullk::Result dense;
    const auto genuine = reference.run_attempt(reference.publish(value), seed, 0,
        [&](const fullk::Input& input) {
            dense = fullk::reference(input);
            return dense;
        });
    require(genuine.status == Status::found && genuine.share, "reference did not prove a real hit");
    const auto tile = genuine.share->tile;
    const auto tiles = fullk::tile_count(value.shape);
    Hit hit;
    hit.winner = (tile.row / fullk::hash_rows) * (value.shape.cols / fullk::hash_cols)
               + tile.col / fullk::hash_cols;
    hit.selected.jackpot_evaluated = hit.selected.jackpot_hit = true;
    hit.selected.jackpot_row = tile.row;
    hit.selected.jackpot_col = tile.col;
    hit.selected.winner = fullk::WinnerTranscript{value.shape, tile.row, tile.col, {}};
    for (int i = 0; i < fullk::milestones; ++i)
        hit.selected.winner->words[i] = dense.transcript[
            static_cast<std::size_t>(i) * tiles + static_cast<std::size_t>(hit.winner)];
    return hit;
}

bool work_evidence(const std::string& text, std::uint64_t expected_tiles) {
    bool found = false;
    std::istringstream lines(text);
    std::string line;
    while (std::getline(lines, line)) {
        std::istringstream input(line);
        std::string tag, id;
        int seq;
        std::int64_t seen, admitted, submit, done, ack;
        std::uint64_t tiles;
        if (!(input >> tag) || tag != "NDRAIN2") continue;
        require(bool(input >> seq >> seen >> admitted >> submit >> done >> ack >> tiles >> id),
                "malformed NDRAIN2 record");
        if (seq != 3) continue;
        require(!found, "duplicate mixed-batch work ACK");
        if (tiles == expected_tiles && id == generation && admitted > 0
                && admitted <= submit && submit <= done && done <= seen && seen <= ack)
            found = true;
    }
    return found;
}

Job wide_job() {
    auto value = parse_message(notify("full161", easy_target())).job;
    value.connection = 1;
    value.gzip = false;
    value.shape = {1536, 5120};
    return value;
}

void exercise_mixed(bool close_during_replay) {
    TemporaryDirectory dir;
    const auto value = wide_job();
    ScriptPool pool;
    pool.push(notify("full161", easy_target()));
    pool.hold_idle(true);
    pool.acknowledge_submits(SubmitBurst::normal);
    Coordinator coordinator;
    MinerLedger ledger(dir.root / "batch.ledger", scope);
    const auto plan = ledger.claim(value);
    Coordinator reference;
    const auto hit = make_hit(reference, value, plan.seed);
    EngineStats stats;
    Control control;
    Events records;
    std::ostream events(&records);
    InferenceGate gate({}, stats.inference_duty, nullptr, &events, control.fd[0], &stats.tiles, generation);
    auto opt = options();
    opt.gate = &gate;
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = 32;
    opt.max_attempts = 16;
    const std::uint64_t tiles = fullk::tile_count(opt.shape);
    unsigned scans = 0, replays = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>& pending) {
        require(scans++ == 0 && count == 16 && !pending, "unexpected mixed scan");
        const auto* first = next();
        const auto* second = next();
        require(first && second && first->signal_attempt == 0 && second->signal_attempt == 1,
                "mixed prefix was not issued");
        control.send(3, 0);
        require(next() == nullptr, "HOLD admitted a new panel");
        require(records.str().find("NDRAIN2 3 ") == std::string::npos,
                "work ACK preceded replay");
        return std::vector<int>{hit.winner, -1};
    };
    const auto compute = [&](const fullk::Input&) {
        require(replays++ == 0, "mixed hit was replayed twice");
        require(records.str().find("NDRAIN2 3 ") == std::string::npos,
                "work ACK appeared inside replay");
        if (close_during_replay) control.close_writer();
        return hit.selected;
    };

    std::atomic<bool> stop{false}, returned{false};
    std::exception_ptr failure;
    control.send(1, 0);
    std::thread worker([&] {
        try { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); }
        catch (...) { failure = std::current_exception(); }
        returned = true;
    });
    StopJoin join{stop, worker};
    require(wait_until([&] { return returned || stats.inference_duty == 0; }, 5000),
            "initial HOLD was not consumed");
    control.send(2, 1000);
    if (close_during_replay) {
        require(wait_until([&] { return returned.load(); }, 20000),
                "channel loss did not stop the engine");
    } else {
        require(wait_until([&] {
            return returned || (stats.accepted == 1 && stats.attempts == 2
                    && stats.cancelled == 14 && records.flushed >= 2);
        }, 20000), "mixed hit was not submitted and drained");
        stop.store(true);
    }
    worker.join();
    if (failure) std::rethrow_exception(failure);
    require(scans == 1 && replays == 1, "mixed batch repeated work");
    require(report_field(ledger.report_json(), "full161", "next") == 16,
            "mixed journal did not consume the full reservation once");
    if (close_during_replay) {
        require(!work_evidence(records.str(), 2 * tiles)
                && stats.submits == 1 && stats.accepted == 1
                && pool.count_method("mining.submit") == 1,
                "channel-loss submission risk was not reproduced");
        return;
    }
    require(!stats.fatal && !stats.errors && stats.attempts == 2 && stats.found == 1
            && stats.misses == 1 && stats.cancelled == 14 && stats.submits == 1
            && stats.accepted == 1 && stats.tiles == 2 * tiles && !stats.unknown && !stats.stale
            && pool.count_method("mining.submit") == 1,
            "mixed accounting changed: " + stats.last_error);
    require(work_evidence(records.str(), 2 * tiles), "mixed work NDRAIN2 missing or invalid");
}

} // namespace

int main() {
    try {
        exercise_mixed(false);
        exercise_mixed(true);
        std::cout << "FULL161 PASS run_miner mixed accounting and NDRAIN2; channel-close submit without work ACK localized\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FULL161: " << error.what() << '\n';
        return 1;
    }
}
