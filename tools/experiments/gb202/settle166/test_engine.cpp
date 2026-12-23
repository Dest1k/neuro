// SPDX-License-Identifier: MIT
// Adapted from FULL161 (e10142f). Only in-memory transport, no CUDA or external pool.
#define main full161_unused_engine_suite
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

namespace {
using namespace neuro;
using namespace neuro::host;
using namespace std::chrono;
const std::string generation(32, 'd');
constexpr char scope[] = "full161";

// The shared test helper increments a non-atomic counter. This fixture also
// checks events on the issuer thread while the driver waits for completion.
void verify(bool ok, const std::string& reason) {
    if (!ok) throw std::runtime_error(reason);
}

enum class Case { normal, loss_in_replay, loss_at_confirm, failed_flush, scan_error };

struct Control {
    int fd[2]{-1, -1};
    Control() { verify(::pipe(fd) == 0, "control pipe"); }
    ~Control() {
        if (fd[0] >= 0) ::close(fd[0]);
        if (fd[1] >= 0) ::close(fd[1]);
    }
    void send(int seq, int duty) const {
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + " " + std::to_string(duty) + (seq == 1 ? " 1\n" : " 0\n");
        verify(::write(fd[1], line.data(), line.size()) == static_cast<ssize_t>(line.size()),
                "control write failed");
    }
    void close_writer() {
        verify(::close(fd[1]) == 0, "control close failed");
        fd[1] = -1;
    }
};

struct Events : std::stringbuf {
    std::atomic<int> flushed{0};
    Case mode;
    Control& control;
    int acks = 0;
    bool closed = false;
    Events(Case which, Control& pipe) : mode(which), control(pipe) {}
    int sync() override {
        ++flushed;
        const auto text = str();
        const auto line = text.substr(text.rfind('\n', text.size() - 2) + 1);
        // confirm_attempt emits resume after drain.finish and before refresh.
        if (mode == Case::loss_at_confirm && line.rfind("NRESUME1 2 ", 0) == 0) {
            control.close_writer();
            closed = true;
        }
        if (line.rfind("NDRAIN2 3 ", 0) == 0) {
            ++acks;
            if (mode == Case::failed_flush) return -1;
        }
        return 0;
    }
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
    verify(genuine.status == Status::found && genuine.share, "reference did not prove a real hit");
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
        verify(bool(input >> seq >> seen >> admitted >> submit >> done >> ack >> tiles >> id),
                "malformed NDRAIN2 record");
        if (seq != 3) continue;
        verify(!found, "duplicate mixed-batch work ACK");
        std::string extra;
        verify(tiles == expected_tiles && id == generation && admitted > 0
                && admitted <= submit && submit <= done && done <= seen && seen <= ack
                && !(input >> extra), "incorrect work ACK");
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

void exercise_mixed(Case mode) {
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
    Events records(mode, control);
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
        verify(scans++ == 0 && count == 16 && !pending, "unexpected mixed scan");
        const auto* first = next();
        const auto* second = next();
        verify(first && second && first->signal_attempt == 0 && second->signal_attempt == 1,
                "mixed prefix was not issued");
        control.send(3, 0);
        verify(next() == nullptr, "HOLD admitted a new panel");
        verify(records.str().find("NDRAIN2 3 ") == std::string::npos,
                "work ACK preceded replay");
        if (mode == Case::scan_error) throw std::runtime_error("test scan failure");
        return std::vector<int>{hit.winner, -1};
    };
    const auto compute = [&](const fullk::Input&) {
        verify(replays++ == 0, "mixed hit was replayed twice");
        verify(records.str().find("NDRAIN2 3 ") == std::string::npos,
                "work ACK appeared inside replay");
        if (mode == Case::loss_in_replay) control.close_writer();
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
    verify(wait_until([&] { return returned || stats.inference_duty == 0; }, 5000),
            "initial HOLD was not consumed");
    control.send(2, 1000);
    if (mode != Case::normal) {
        verify(wait_until([&] { return returned.load(); }, 20000),
                "channel loss did not stop the engine");
    } else {
        verify(wait_until([&] {
            return returned || (stats.accepted == 1 && stats.attempts == 2
                    && stats.cancelled == 14 && records.flushed >= 2);
        }, 20000), "mixed hit was not submitted and drained");
        stop.store(true);
    }
    worker.join();
    if (failure) std::rethrow_exception(failure);
    const bool ok = mode == Case::normal;
    const bool backend = mode == Case::scan_error;
    const bool flush = mode == Case::failed_flush;
    const auto report = ledger.report_json();
    verify(scans == 1 && replays == (backend ? 0u : 1u), "wrong scan/replay count");
    verify(ledger.healthy() && report_field(report, "full161", "next") == 16 &&
           report_field(report, "full161", "uncertain") == 0, "wrong journal state");
    const char* cause = backend ? "test scan failure" : flush ? "controlled scan confirmation failed" :
                        mode == Case::loss_at_confirm ? "controlled scan signal lost" : "replay control revoked";
    if (ok) verify(!stats.fatal && !stats.errors, "normal control: " + stats.last_error);
    else verify(stop && stats.fatal && stats.errors == 1 && stats.last_error == cause,
                std::string("expected ") + cause + " got " + stats.last_error);
    verify(records.closed == (mode == Case::loss_at_confirm), "wrong close point");
    verify(records.acks == int(ok || flush) && bool(events) == !flush, "ACK write count/state");
    if (ok || flush) verify(work_evidence(records.str(), 2 * tiles), "missing work ACK line");
    else verify(records.str().find("NDRAIN2 3 ") == std::string::npos, "work ACK after failure");
    verify(stats.submits == unsigned(ok) && stats.accepted == unsigned(ok) &&
           !stats.unknown && !stats.rejected && pool.count_method("mining.submit") == int(ok),
           "incorrect submission");
    verify(stats.attempts == (backend ? 0u : 2u) && stats.found == unsigned(!backend) &&
           stats.misses == unsigned(!backend) && stats.cancelled == (backend ? 15u : 14u) &&
           stats.tiles == (backend ? 0 : 2 * tiles) && stats.stale == unsigned(!ok && !backend),
           "work accounting");
    // A next cursor can hide a still-open hit. Close only the untouched test
    // tail and require the complete series to fold with exactly one outcome.
    for (unsigned i = 16; i < 64; ++i) {
        ledger.reserve_attempt(plan.series, i, true);
        ledger.finish(plan.series, i, AttemptOutcome::cancelled);
    }
    const auto sum = ledger.folded();
    verify(sum.misses == unsigned(!backend) && sum.cancelled == (backend ? 63u : 62u) &&
           sum.discarded == unsigned(!ok && !backend) && sum.accepted == unsigned(ok) &&
           sum.errors == unsigned(backend) && !sum.interrupted && !sum.rejected, "wrong folded ledger");
    std::cout << "SETTLE166 PASS " << (ok ? "normal" : cause) << " accepted=" << sum.accepted
              << " discarded=" << sum.discarded << " ACK writes=" << records.acks << std::endl;
}
} // namespace

int main() {
    try {
        for (auto mode : {Case::normal, Case::loss_in_replay, Case::loss_at_confirm,
                          Case::failed_flush, Case::scan_error})
            exercise_mixed(mode);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "SETTLE166: " << error.what() << '\n';
        return 1;
    }
}
