// SPDX-License-Identifier: MIT
// Linux CPU fixture. Reuse the in-memory pool without invoking the upstream test main.
#define main active209_unused_engine_suite
#include "../../../../native/tests/miner_engine_test.cpp"
#undef main

namespace {
using namespace std::chrono;

struct Control {
    int fd[2];
    Control() { require(::pipe(fd) == 0, "control pipe"); }
    ~Control() { ::close(fd[0]); ::close(fd[1]); }
    void send(int seq, int duty) const {
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + " " + std::to_string(duty) + (seq == 1 ? " 1\n" : " 0\n");
        if (::write(fd[1], line.data(), line.size()) != static_cast<ssize_t>(line.size()))
            throw std::runtime_error("short control write");
    }
};

struct Events : std::stringbuf {
    std::atomic<int> flushed{0};
    int fail_at = 0;
    int sync() override { return ++flushed == fail_at ? -1 : 0; }
};

void exercise(bool broken_sink = false, bool empty = false) {
    const auto now = [] { return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count(); };
    TemporaryDirectory dir;
    ScriptPool pool;
    pool.push(notify("active209", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(dir.root / "batch.ledger", "active209");
    EngineStats stats;
    Control control;
    Events records;
    if (broken_sink) records.fail_at = 2;
    std::ostream events(&records);
    const std::string generation(32, 'd');
    InferenceGate gate({}, stats.inference_duty, nullptr, &events, control.fd[0], &stats.tiles, generation);
    auto opt = options();
    opt.gate = &gate;
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = 32;
    const unsigned first = empty ? 0u : 1u;
    opt.max_attempts = first + 15 + 32;
    const std::uint64_t tiles = neuro::fullk::tile_count(opt.shape);
    std::int64_t grant[3]{}, returning[3]{};
    std::atomic<unsigned> grants{0};
    unsigned scans = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>& pending) {
        const auto n = scans++;
        const unsigned expected_count = 32;
        const auto next_index = n == 2 ? 32 : 32 * (n + 1);
        const auto actual_next = report_field(ledger.report_json(), "active209", "next");
        if (n >= 3 || grants.load() != n + 1 || count != expected_count || pending ||
            actual_next != next_index)
            throw std::runtime_error("wrong reservation or scan: n=" + std::to_string(n) +
                " count=" + std::to_string(count) + " expected=" + std::to_string(expected_count) +
                " next=" + std::to_string(actual_next) + " expected_next=" + std::to_string(next_index) +
                " grants=" + std::to_string(grants.load()) + " pending=" + std::to_string(bool(pending)));
        const unsigned issued = n == 0 ? first : n == 1 ? 15 : 32;
        for (unsigned i = 0; i < issued; ++i) {
            const auto* panel = next();
            if (!panel || panel->signal_attempt != (n == 2 ? 0 : 32 * n) + i)
                throw std::runtime_error("wrong index after HOLD");
        }
        if (n < 2) {
            control.send(n == 0 ? 3 : 5, 0);
            if (next() != nullptr || records.flushed != int(2 * n + 1 - unsigned(empty && n)))
                throw std::runtime_error("issued after HOLD or acknowledged inside scan");
        }
        std::vector<int> misses(issued, -1);
        returning[n] = now();
        return misses;
    };

    std::atomic<bool> stop{false}, returned{false};
    std::exception_ptr failure;
    control.send(1, 0);
    std::thread worker([&] {
        try { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); }
        catch (...) { failure = std::current_exception(); }
        returned = true;
    });
    StopJoin join{stop, worker};
    for (unsigned n = 0; n < 3; ++n) {
        const unsigned done = n == 0 ? 0 : n == 1 ? first : (first + 15);
        require(wait_until([&] {
            return returned || (records.flushed == int(2 * n + 1 - unsigned(empty && n)) && stats.inference_duty == 0 &&
                   stats.jobs && stats.attempts == done && stats.cancelled == 32 * n - done);
        }, 5000), "missing drain or unsettled reservation");
        if (returned) break;
        require(stats.tiles == done * tiles, "wrong work at HOLD");
        grant[n] = now();
        grants = n + 1;
        control.send(2 * (n + 1), 1000);
    }
    require(wait_until([&] { return returned.load(); }, 5000), "attempt limit did not stop engine");
    worker.join();
    if (failure) std::rethrow_exception(failure);
    if (broken_sink) {
        require(stats.fatal && scans == 1 && stats.attempts == 1 && stats.cancelled == 31 &&
                stats.tiles == tiles && records.flushed == 2 &&
                report_field(ledger.report_json(), "active209", "next") == 32 &&
                records.str().find("NDRAIN2 3 ") == std::string::npos, "partial ACK retries or lost accounting");
        return;
    }
    require(!stats.fatal && !stats.errors, "engine error: " + stats.last_error);
    require(scans == 3 && stats.attempts == 47 + first && stats.misses == 47 + first &&
            stats.cancelled == 49 - first && stats.tiles == tiles * (47 + first) && !stats.submits &&
            report_field(ledger.report_json(), "active209", "next") == 32, "wrong final accounting");

    std::istringstream trace(records.str());
    std::int64_t last = 0, admitted = 0;
    std::string tag, id;
    for (unsigned n = 0; n < 3; ++n) {
        std::int64_t seen, start, submit, done, ack, previous;
        std::uint64_t count;
        unsigned seq;
        require((trace >> tag >> seq >> seen >> start >> submit >> done >> ack >> count >> id) &&
                tag == "NDRAIN2" && seq == 2 * n + 1 && id == generation &&
                start == admitted && start <= submit && submit <= done && done == last &&
                seen > 0 && done <= seen && seen <= ack && ack <= grant[n] &&
                count == tiles * (n == 0 ? 0 : n == 1 ? first : (first + 15)), "invalid drain evidence");
        if (empty && n == 0) continue;
        require((trace >> tag >> seq >> last >> admitted >> previous) &&
                tag == "NRESUME1" && seq == 2 * n + 2 && previous == done &&
                grant[n] <= admitted && admitted <= returning[n] && returning[n] <= last,
                "stale or premature resume");
    }
    require(records.flushed == (empty ? 5 : 6) && !(trace >> tag), "extra gate events");
}
} // namespace

int main() {
    try {
        exercise();
        exercise(true);
        exercise(false, true);
        std::cout << "ACTIVE209 PASS width 32, two HOLD cycles, full-series accounting, failed sink and empty scan\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
