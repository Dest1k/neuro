// SPDX-License-Identifier: MIT
// Linux CPU test. Scripted pool and synthetic arithmetic, real engine and NIF1 pipe.
#define main miner_engine_reference_main
#include "miner_engine_test.cpp"
#undef main
#include "row_owner.hpp"

static unsigned fills;
extern "C" int __real_pearl_fill_random_a_row(const uint8_t*, int, int, int, int8_t*, int*);
extern "C" int __wrap_pearl_fill_random_a_row(const uint8_t* s, int n, int m, int k,
                                              int8_t* a, int* row) {
    ++fills;
    return __real_pearl_fill_random_a_row(s, n, m, k, a, row);
}

namespace {
using neuro::pearl::RowOwner;
struct Channel {
    int fd[2];
    Channel() { require(::pipe(fd) == 0, "pipe"); }
    ~Channel() { ::close(fd[0]); ::close(fd[1]); }
    void send(int seq, int duty, bool release = false) const {
        using namespace std::chrono;
        const auto now = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto frame = "NIF1 " + std::to_string(now) + " " + std::to_string(seq)
                         + " " + std::to_string(duty) + (release ? " 1\n" : " 0\n");
        if (::write(fd[1], frame.data(), frame.size()) != ssize_t(frame.size()))
            throw std::runtime_error("control write");
    }
};

enum class Case { plain, hold, stale, paced };
void trial(bool use, bool proofs, Case mode) {
    TemporaryDirectory dir;
    ScriptPool pool;
    Coordinator coord;
    MinerLedger ledger(dir.root / "trial.bin", "rowengine");
    EngineStats stats;
    std::atomic<bool> stop{false};
    Channel control;
    std::ostringstream events;
    const std::string generation(32, 'd');
    InferenceGate gate({}, stats.inference_duty, nullptr, &events, control.fd[0], &stats.tiles, generation);
    RowOwner owner;
    auto opt = options();
    opt.gate = &gate;
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.proof_worker = proofs;
    opt.row_owner = use ? &owner : nullptr;
    const unsigned limit = mode == Case::plain ? 65 : 3;
    opt.max_attempts = limit;
    std::vector<unsigned> before, indices;
    unsigned generated = 0, mark = fills;
    const Compute compute = [&](const neuro::fullk::Input& x) {
        if (!x.device_jackpot || !x.device_fuse_a) throw std::runtime_error("unexpected panel");
        indices.push_back(x.signal_attempt);
        before.push_back(fills - mark);
        mark = fills;
        RowOwner::pending(opt.row_owner);
        generated += fills - mark;
        mark = fills;
        if (before.size() == 1) {
            // In the default build let the normal 3 ms control poll fall due
            // inside this synthetic compute, before the next gate.wait().
            if (mode == Case::hold || mode == Case::paced)
                std::this_thread::sleep_for(std::chrono::milliseconds(6));
            if (mode == Case::hold) control.send(3, 0, true);
            if (mode == Case::paced) control.send(3, 900);
            if (mode == Case::stale) std::this_thread::sleep_for(std::chrono::milliseconds(380));
        }
        return miss_result(x);
    };
    control.send(1, 0, true);
    pool.push(notify("job-a", miss_target()));
    std::thread worker([&] { run_miner(coord, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stats.jobs == 1 && stats.inference_duty == 0; }, 5000), "initial HOLD");
    control.send(2, 1000);
    if (mode == Case::hold || mode == Case::stale) {
        const int paused = mode == Case::hold ? 0 : -1;
        require(wait_until([&] { return stats.attempts == 1 && stats.inference_duty == paused; },
                           5000), "missing pause after first miss");
        control.send(mode == Case::hold ? 4 : 3, 1000);
    }
    require(wait_until([&] { return stats.attempts == limit || stats.fatal; }, 5000), "attempt timeout");
    stop = true;
    pool.wake_receive();
    worker.join();
    require(!stats.fatal && stats.misses == limit && stats.submits == 0 && stats.cancelled == 0 &&
            stats.tiles == limit * neuro::fullk::tile_count(opt.shape), "settlement");
    require(before.size() == limit && indices.size() == limit, "wrong call count");
    unsigned prepares = 0;
    for (unsigned n : before) prepares += n;
    std::cout << "owner=" << use << " proofs=" << proofs << " mode=" << int(mode)
              << " attempts=" << limit << " prepare=" << prepares << " pending=" << generated
              << " second=" << before[1] << std::endl;
    if (mode == Case::hold) {
        std::istringstream lines(events.str());
        std::string line;
        int acks = 0;
        while (std::getline(lines, line)) {
            if (line.rfind("NDRAIN2 3 ", 0)) continue;
            std::istringstream in(line);
            std::string kind, gen;
            std::int64_t seq, seen, admit, submit, done, ack, tiles;
            require(bool(in >> kind >> seq >> seen >> admit >> submit >> done >> ack >> tiles >> gen)
                    && seq == 3 && gen == generation && tiles == 61440 && 0 < admit && admit <= submit
                    && submit <= done && done <= seen && seen <= ack, "early or incorrect ACK");
            ++acks;
        }
        require(acks == 1, "wrong ACK count");
    }
    for (unsigned i = 0; i < limit; ++i) {
        require(indices[i] == i % 64, "attempt order");
        const bool resumed = i == 1 && (mode == Case::hold || mode == Case::stale);
        require(before[i] == unsigned(!use || i % 64 == 0 || resumed), "forecast lifetime");
    }
    require(generated == (use ? limit - limit / 64 : 0), "pending count");
}
} // namespace

int main() {
    try {
        for (bool proofs : {false, true}) {
            trial(false, proofs, Case::plain);
            for (auto c : {Case::plain, Case::hold, Case::stale, Case::paced}) trial(true, proofs, c);
        }
    } catch (const std::exception& e) {
        std::cerr << e.what() << std::endl;
        return 1;
    }
    return 0;
}
