// SPDX-License-Identifier: MIT
// Standalone Linux x86-64 CPU characterization test. No production hooks.
// Test-only GNU ld --wrap. Keep the real coordinator, builder and verifier.
#include "neuro/pearl_proof.hpp"
#include <sys/ioctl.h>
#include <type_traits>

namespace proof_drain {
using namespace neuro::host;
using namespace std::chrono;
using Launch = std::function<bool()>;
using Member = Result (Coordinator::*)(const Ticket&, const Seed&, std::uint32_t, const Compute&,
                                       const Checkpoint&, bool, const Launch&);
static_assert(std::is_same_v<decltype(&Coordinator::run_attempt), Member>);
using Attempt = Result(Coordinator*, const Ticket&, const Seed&, std::uint32_t, const Compute&,
                       const Checkpoint&, bool, const Launch&);
extern Attempt original asm("__real_" NEURO_TEST_RUN_ATTEMPT);
extern Attempt wrapped asm("__wrap_" NEURO_TEST_RUN_ATTEMPT);
Checkpoint observe;  // Installed before starting the only engine, cleared after join.
Result wrapped(Coordinator* self, const Ticket& job, const Seed& seed, std::uint32_t index,
               const Compute& compute, const Checkpoint& timing, bool defer, const Launch& allow) {
    return original(self, job, seed, index, compute, [&](Stage stage, const Ticket& ticket) {
        if (timing) timing(stage, ticket);
        observe(stage, ticket);
    }, defer, allow);
}

// Armed after building one proof on the coordinator thread. Change only the
// verification input, passing through the actual verdict and error unchanged.
using Verify = decltype(neuro::proof::verify_plain);
extern Verify real_verify asm("__real_" NEURO_TEST_VERIFY);
extern Verify test_verify asm("__wrap_" NEURO_TEST_VERIFY);
thread_local bool* reject_once = nullptr;
neuro::proof::Verification test_verify(const std::vector<std::uint8_t>& header,
                                      std::string_view proof, const neuro::proof::Target& target,
                                      int version) {
    if (!reject_once) return real_verify(header, proof, target, version);
    auto* observed = reject_once;
    reject_once = nullptr;
    auto other = header;
    other.at(0) ^= 1;
    const auto verdict = real_verify(other, proof, target, version);
    *observed = !verdict.valid && !verdict.error.empty();
    return verdict;
}

struct Channel {
    int fd[2];
    Channel() { require(!::pipe(fd), "cannot create permit pipe"); }
    ~Channel() { ::close(fd[0]); ::close(fd[1]); }
    int send(int seq, int rate) const {
        const auto now = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto frame = "NIF1 " + std::to_string(now) + " " + std::to_string(seq)
                         + " " + std::to_string(rate) + (seq == 1 ? " 1\n" : " 0\n");
        require(::write(fd[1], frame.data(), frame.size()) == ssize_t(frame.size()), "permit write");
        return int(frame.size());
    }
    int queued() const {
        // Query only the writer's end. No test code reads the control channel.
        int bytes = -1;
        require(!::ioctl(fd[1], FIONREAD, &bytes), "pending byte count");
        return bytes;
    }
};

struct Flushed : std::stringbuf {
    std::atomic<int> count{0};
    int sync() override { ++count; return 0; }
};

using Clock = AttemptProfile::Clock;
std::int64_t ns(Clock::time_point t) {
    return duration_cast<nanoseconds>(t.time_since_epoch()).count();
}

enum class Outcome { verified, replaced, checkpoint_error, rejected, rejected_with_pending };

void trial(const fs::path& path, const char* name, Stage boundary, unsigned index,
           Outcome outcome = Outcome::verified, int hold_ms = 12, bool replace_on_error = false) {
    const bool replaced = outcome == Outcome::replaced;
    const bool pending = outcome == Outcome::rejected_with_pending;
    const bool invalid = outcome == Outcome::rejected || pending;
    const bool error = outcome == Outcome::checkpoint_error || invalid;
    bool rejection_observed = false;  // Read only after joining the worker.
    const auto expected = index + unsigned(outcome == Outcome::verified);
    ScriptPool pool;
    if (!pending) pool.acknowledge_submits(SubmitBurst::normal);
    Coordinator coordinator;
    MinerLedger ledger(path, "proof-drain");
    EngineStats stats;
    AttemptProfile timing;
    Flushed records;
    std::ostream events(&records);
    Channel channel;
    const std::string generation(32, 'b');
    InferenceGate gate({}, stats.inference_duty, nullptr, &events, channel.fd[0], &stats.tiles, generation);
    auto opt = options();
    opt.gate = &gate;
    opt.timing = &timing;
    opt.defer_a_noise = true;
    opt.max_attempts = 3;  // Never let the attempt cap stand in for the hold.
    const auto grid = neuro::fullk::tile_count(opt.shape);
    Gate barrier;
    Clock::time_point entered{}, departed{}, callback_done{};
    int stops = 0;
    std::atomic<bool> stop{false};
    std::atomic<unsigned> calls{0};
    observe = [&](Stage stage, const Ticket& ticket) {
        if (!ticket.attempt || ticket.attempt->index != index) return;
        if (index && stage == Stage::before_prepare &&
            !wait_until([&] { return (pending ? stats.submits : stats.accepted) == 1 || stop.load(); }, 2000))
            throw std::runtime_error("first scripted submission or acceptance missing");
        if (invalid && stage == Stage::after_proof) reject_once = &rejection_observed;
        if (stage != boundary) return;
        ++stops;
        callback_done = timing.pending.done;
        entered = Clock::now();
        barrier.mark();
        barrier.pass();
        departed = Clock::now();
        if (outcome == Outcome::checkpoint_error) throw std::runtime_error("injected checkpoint error");
    };
    const Compute compute = [&](const neuro::fullk::Input& input) {
        ++calls;
        return deferred_hit(input);
    };
    channel.send(1, 0);
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker, &barrier};
    require(wait_until([&] { return records.count == 1 && stats.inference_duty == 0; }, 2000), "trim");
    pool.push(notify("drain", easy_target()));
    channel.send(2, 1000);
    require(barrier.wait_finished(1, 5000), "proof checkpoint missing");
    const auto frozen = [&] {
        return records.count == int(1 + index) && stats.inference_duty == 1000 &&
               calls == index + 1 && stats.tiles == index * grid && stats.attempts == index &&
               stats.found == index && stats.submits == index && stats.accepted == (pending ? 0u : index) &&
               pool.count_method("mining.submit") == int(index) && !stats.fatal;
    };
    require(frozen(), "unexpected prior work or premature credit");
    const auto begin = Clock::now();
    const int size = channel.send(3, 0);
    const auto written = Clock::now();
    if (replaced || replace_on_error) {
        pool.push(notify("replacement", miss_target()));
        require(wait_until([&] { return stats.jobs == 2; }, 2000), "job did not change");
    }
    // A controlled delay, never the synchronization mechanism or an SLO.
    std::this_thread::sleep_for(milliseconds(hold_ms));
    require(frozen() && channel.queued() == size, "early control read, ACK or credit inside barrier");
    const auto released = Clock::now();
    barrier.release_all();
    require(wait_until([&] {
        // An unexpected success on an error path must fail with its cause,
        // without waiting for the accepted count to stop at the old value.
        if (error) return stats.fatal.load() || records.count >= 3;
        return stats.fatal || (records.count == 3 && stats.inference_duty == 0 &&
                               stats.accepted == expected && stats.cancelled == unsigned(replaced));
    }, 5000), "neither final HOLD nor fatal error observed");
    if (pending) {
        require(stats.fatal && stats.submits == 1 && !stats.accepted, "invalid proof must precede reply");
        pool.push(R"({"id":2,"result":true})");
    }
    if (!error) {
        channel.send(4, 0);
        require(wait_until([&] { return records.count == 4; }, 2000), "zero renewal missing");
    }
    stop.store(true);
    worker.join();
    observe = {};
    require(rejection_observed == invalid, "unexpected verification verdict for wrong job");
    if (replace_on_error) {
        std::cout << name << " index=" << index << " verifier_rejected=" << rejection_observed
                  << " fatal=" << stats.fatal.load() << " cancelled=" << stats.cancelled.load()
                  << " ack=" << (records.str().find("NDRAIN2 3 ") != std::string::npos)
                  << " accepted=" << stats.accepted.load()
                  << " next=" << report_field(ledger.report_json(), "drain", "next") << '\n';
        require(error && stats.fatal && !stats.cancelled && records.count == int(1 + index),
                "replacement masked failure or emitted a success event");
    }
    require(stops == 1 && released <= departed && channel.queued() == (error ? size : 0),
            "unexpected checkpoint return or control consumption");
    require(calls == index + 1 && stats.fatal == error && stats.errors == unsigned(error)
            && stats.attempts == expected && stats.found == expected && stats.accepted == expected
            && stats.tiles == expected * grid && stats.submits == expected && !stats.misses
            && !stats.unknown && !stats.rejected && !stats.stale && !stats.unmatched_responses
            && stats.cancelled == unsigned(replaced) && pool.count_method("mining.submit") == int(expected)
            && timing.hits.size() == expected && ledger.healthy()
            && report_field(ledger.report_json(), "drain", "next") == int(index + 1)
            && report_field(ledger.report_json(), "drain", "uncertain") == 0,
            "lost, duplicated or prematurely counted work");
    std::istringstream trace(records.str());
    std::string tag, identity;
    std::int64_t seq, seen, admit, submit, done, ack, resume, first, previous;
    std::uint64_t tiles;
    auto drain = [&](int n, std::uint64_t total) {
        require((trace >> tag >> seq >> seen >> admit >> submit >> done >> ack >> tiles >> identity)
                && tag == "NDRAIN2" && seq == n && identity == generation && tiles == total
                && seen > 0 && admit <= submit && submit <= done && done <= seen && seen <= ack,
                "invalid drain or ACK tile snapshot");
    };
    drain(1, 0);
    require(!admit && !submit && !done, "trim counted work");
    if (expected || replaced) {
        const auto first_done = expected ? timing.hits.front().done : callback_done;
        require((trace >> tag >> seq >> resume >> first >> previous) && tag == "NRESUME1"
                && seq == 2 && !previous && first >= ack && first <= resume
                && resume == ns(first_done), "missing or stale first resume");
    }
    if (error) {
        const char* cause = invalid ? "real proof verification failed:" : "injected checkpoint error";
        require(records.count == int(1 + index) && !(trace >> tag) &&
                stats.last_error.find(cause) != std::string::npos,
                "proof error produced a success event or lost its cause");
        std::cout << name << (invalid ? " verifier_rejected=1" : " checkpoint_error=1")
                  << " accepted=" << expected << " final_ack=0\n";
        return;
    }
    drain(3, expected * grid);
    require(done == ns(callback_done) && done <= ns(entered) && entered <= begin && begin <= written
            && written <= released && ns(departed) <= seen &&
            (index ? admit > resume : admit == first), "HOLD timing mismatch");
    std::cout << name << " index=" << index << " tiles=" << tiles << " accepted=" << expected
              << " cancelled=" << stats.cancelled.load() << " done=" << done << " entered=" << ns(entered)
              << " write_start=" << ns(begin) << " written=" << ns(written) << " released=" << ns(released)
              << " departed=" << ns(departed) << " queued_bytes=" << size << " seen=" << seen << " ack=" << ack;
    if (!replaced) {
        const auto& hit = timing.hits.at(index);
        const auto point = boundary == Stage::before_proof ? hit.before_proof :
                           boundary == Stage::after_proof ? hit.after_proof : hit.after_verify;
        const auto next = boundary == Stage::before_proof ? hit.after_proof : hit.after_verify;
        require(hit.done == callback_done && hit.done <= hit.before_proof &&
                hit.before_proof <= hit.after_proof && hit.after_proof <= hit.after_verify &&
                point <= entered && (boundary == Stage::after_verify || departed <= next) &&
                ns(hit.after_verify) <= seen && ack <= ns(hit.ledger_begin) &&
                hit.ledger_begin <= hit.ledger_end && hit.ledger_end <= hit.finish, "wrong proof order");
        std::cout << " before_proof=" << ns(hit.before_proof) << " after_proof=" << ns(hit.after_proof)
                  << " after_verify=" << ns(hit.after_verify) << " ledger_begin=" << ns(hit.ledger_begin);
    }
    const auto a = admit, s = submit, last = done, edge = ack;
    drain(4, expected * grid);
    require(admit == a && submit == s && done == last && seen >= edge && !(trace >> tag),
            "work changed on zero renewal or unexpected event");
    std::cout << " renewed=1\n";
}
} // namespace proof_drain

int main() {
    using namespace proof_drain;
    try {
        TemporaryDirectory dir;
        trial(dir.root / "control", "control", Stage::after_proof, 1, Outcome::verified, 0);
        trial(dir.root / "before", "before", Stage::before_proof, 1);
        trial(dir.root / "after", "after", Stage::after_proof, 1);
        trial(dir.root / "checked", "checked", Stage::after_verify, 1);
        trial(dir.root / "first", "first", Stage::after_proof, 0);
        trial(dir.root / "replace", "replace", Stage::after_proof, 1, Outcome::replaced);
        trial(dir.root / "late", "late_replace", Stage::after_verify, 1, Outcome::replaced);
        trial(dir.root / "error", "error", Stage::after_verify, 1, Outcome::checkpoint_error);
        trial(dir.root / "initial", "initial_error", Stage::after_verify, 0, Outcome::checkpoint_error);
        trial(dir.root / "reject", "reject", Stage::after_verify, 1, Outcome::rejected);
        trial(dir.root / "pending_reject", "pending_reject", Stage::after_proof, 1, Outcome::rejected_with_pending);
        trial(dir.root / "initial_reject", "initial_reject", Stage::after_verify, 0, Outcome::rejected);
        trial(dir.root / "late_first", "late_first", Stage::after_verify, 0, Outcome::replaced, 0);
        for (unsigned index : {0u, 1u}) {
            const auto replace = [&](const char* name, Stage boundary, Outcome outcome) {
                const auto path = dir.root / (std::string(name) + std::to_string(index));
                trial(path, name, boundary, index, outcome, 0, true);
                MinerLedger reopened(path, "proof-drain");
                require(reopened.healthy() &&
                        report_field(reopened.report_json(), "drain", "next") == int(index + 1) &&
                        report_field(reopened.report_json(), "drain", "uncertain") == 0,
                        "failed index lost on reopen");
            };
            replace("reject_replace", Stage::after_verify, Outcome::rejected);
            replace("checkpoint_replace", Stage::after_verify, Outcome::checkpoint_error);
            replace("built_replace", Stage::after_proof, Outcome::checkpoint_error);
            replace("tile_replace", Stage::before_proof, Outcome::checkpoint_error);
        }
        std::cout << "PASS proof-drain checks=" << checks << '\n';
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
    return 0;
}
