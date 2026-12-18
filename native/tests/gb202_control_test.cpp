// SPDX-License-Identifier: MIT
// CPU-only control experiment. One real gate reader and a synthetic command issuer.
#include "neuro/compute_suspend.hpp"
#include "neuro/inference_gate.hpp"
#include "neuro/miner_ledger.hpp"

#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <future>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#else
#include <unistd.h>
#endif

namespace {
using namespace neuro::host;
using namespace std::chrono;
namespace fs = std::filesystem;

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

struct Pipe {
    int fd[2];
    Pipe() {
#ifdef _WIN32
        require(!_pipe(fd, 4096, _O_BINARY), "create pipe");
#else
        require(!::pipe(fd), "create pipe");
#endif
    }
    ~Pipe() {
        for (auto end : fd) {
#ifdef _WIN32
            _close(end);
#else
            close(end);
#endif
        }
    }
    void send(int seq, int rate) const {
        const auto now = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(now) + " " + std::to_string(seq)
                        + " " + std::to_string(rate) + (seq == 1 ? " 1\n" : " 0\n");
#ifdef _WIN32
        const int n = _write(fd[1], line.data(), static_cast<unsigned>(line.size()));
#else
        const auto n = write(fd[1], line.data(), line.size());
#endif
        require(n > 0 && static_cast<std::size_t>(n) == line.size(), "write permit");
    }
};

enum class Case { normal, lost_reply, invalidated, fault };

void check(const fs::path& path, Stage pause, Case mode) {
    Pipe pipe;
    std::ostringstream events;
    std::atomic<int> duty{-1};
    InferenceGate gate({}, duty, nullptr, &events, pipe.fd[0]);
    pipe.send(1, 0);
    require(!gate.admit_prepared() && duty == 0, "missing startup trim");
    const auto startup = events.str();
    Job job;
    job.job_id = "cpu-control";
    job.shape = {1536, 5120};
    job.header.fill(0xaa);
    job.target.fill(0xff);
    job.target[0] = job.target[1] = 0;
    job.target[2] = 0x1f; // Same easy synthetic target as miner_engine_test.
    const bool success = mode == Case::normal || mode == Case::lost_reply;
    MinerPlan plan;
    {
        MinerLedger ledger(path, "cpu-control");
        job.connection = ledger.next_connection();
        plan = ledger.claim(job);
        ledger.reserve_attempt(plan.series, plan.index);
        Coordinator coordinator;
        const auto ticket = coordinator.publish(job);
        // Recreate just the winning panel, never claim a full grid was scanned.
        neuro::pearl::Request request;
        request.shape = job.shape;
        request.cert_version = job.cert_version;
        request.header.assign(job.header.begin(), job.header.end());
        request.seed.assign(plan.seed.begin(), plan.seed.end());
        request.attempt_index = plan.index;
        request.defer_a_noise = request.narrow_deferred = true;
        auto prepared = neuro::pearl::prepare_zero_b(request);
        const auto panel = neuro::pearl::materialize_proof_panel(prepared, 0, 0);
        int callbacks = 0;
        bool held = false;
        std::int64_t done = 0, verified = 0;
        const Compute compute = [&](const neuro::fullk::Input& input) {
            const auto start = gate.begin_compute();
            ++callbacks;
            require(input.signal_stamp == prepared.signal_stamp &&
                    input.signal_attempt == plan.index &&
                    input.bt_resident_stamp == prepared.noisy.bt_resident_stamp, "panel mismatch");
            const auto dense = neuro::fullk::reference(panel);
            neuro::fullk::Result result;
            result.jackpot_evaluated = result.jackpot_hit = true;
            result.jackpot_row = result.jackpot_col = 0;
            result.winner = neuro::fullk::WinnerTranscript{input.shape, 0, 0, {}};
            for (int i = 0; i < neuro::fullk::milestones; ++i)
                result.winner->words[i] = dense.transcript[i * neuro::fullk::tile_count(panel.shape)];
            done = duration_cast<nanoseconds>(gate.finish(start).time_since_epoch()).count();
            return result;
        };
        std::future<void> control;
        const Checkpoint checkpoint = [&](Stage stage, const Ticket&) {
            if (stage == Stage::after_verify) {
                verified = duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
                require(held && !ComputeLease(true) && events.str() == startup,
                        "hold lifted or ACK emitted while checking");
            }
            if (stage != pause) return;
            // Keep the entire gate and its events on this one thread.
            // Simulate an independent stop signal at the command issuer.
            control = std::async(std::launch::async, [&] {
                pipe.send(3, 0);
                suspend_compute(false);
                require(!ComputeLease(true), "new lease during proof hold");
                if (mode == Case::invalidated) coordinator.invalidate();
                pipe.send(4, 1000);
            });
            require(control.wait_for(seconds(3)) == std::future_status::ready,
                    "pause blocked behind proof work");
            control.get();
            bool blocked = false;
            try { (void)gate.admit_prepared(); }
            catch (const std::logic_error&) { blocked = true; }
            require(blocked && compute_suspended() && callbacks == 1 && events.str() == startup,
                    "unfinished result allowed a grant, resume or ACK");
            held = true;
            if (mode == Case::fault) throw std::runtime_error("injected post-proof fault");
        };
        pipe.send(2, 1000);
        const auto result = coordinator.run_attempt(ticket, plan.seed, plan.index, compute, checkpoint,
                                                    true, [&] { return gate.admit_prepared(); });
        if (control.valid()) control.get(); // Join only after run_attempt released its lease.
        require(held && callbacks == 1 && done && compute_suspended() && events.str() == startup,
                "missing independent pause or premature event");
        const auto expected = success ? Status::found :
                              mode == Case::invalidated ? Status::cancelled : Status::error;
        require(result.status == expected && bool(verified) == success && bool(result.share) == success
                    && result.tiles_scanned == 1,
                "unexpected proof outcome");
        if (mode == Case::fault)
            require(result.error == "injected post-proof fault", "wrong fault");

        // Match the engine's distinct paths for found, cancelled and failed attempts.
        if (result.status != Status::error) gate.confirm_attempt(success);
        if (success) {
            std::istringstream rows(events.str().substr(startup.size()));
            std::string first, second;
            int resume_seq, hold_seq;
            std::int64_t resume_done, admitted, previous, seen, admit, submit, end, ack;
            require((rows >> first >> resume_seq >> resume_done >> admitted >> previous
                          >> second >> hold_seq >> seen >> admit >> submit >> end >> ack)
                        && first == "NRESUME1" && resume_seq == 2 && !previous
                        && second == "NDRAIN1" && hold_seq == 3 && admitted == admit
                        && resume_done == done && end == done && admit <= submit && submit <= done
                        && done <= verified && verified <= seen && seen <= ack && !(rows >> first)
                        && duty == 0, "queued grant overtook hold or ACK preceded verification");
        } else if (mode == Case::fault) {
            require(events.str() == startup, "failed attempt produced resume or drain");
        }
        ledger.finish(plan.series, plan.index, success ? AttemptOutcome::found :
                      mode == Case::invalidated ? AttemptOutcome::cancelled : AttemptOutcome::error);
        int sends = 0;
        const Sink sink = [&](const Share& share) {
            require(!share.proof_b64.empty(), "missing proof");
            ledger.intent(plan.series, plan.index, job.connection, 7);
            ++sends;
            return true;
        };
        require(coordinator.commit(result, sink) == success && !coordinator.commit(result, sink)
                    && sends == int(success), "lost or repeated local handoff");
        if (mode == Case::normal) ledger.response(plan.series, plan.index, job.connection, 7, true);
        // Lost reply deliberately closes with a pending intent.
        require(!ComputeLease(true), "queued grant bypassed pause");
        if (success) {
            const auto before = events.str();
            resume_compute();
            ComputeLease next(true);
            require(next && gate.admit_prepared() && duty == 1000 && events.str() == before,
                    "pending grant lost or reported work before launch");
        } else {
            // A cancellation can confirm a returned callback but yields no share.
            if (mode == Case::invalidated)
                require(!gate.admit_prepared() && duty == 0 &&
                        events.str().find("NDRAIN1 3 ") != std::string::npos, "lost hold after cancel");
            resume_compute();
        }
    }
    MinerLedger reopened(path, "cpu-control");
    const auto report = reopened.report_json();
    job.connection = reopened.next_connection();
    const auto next = reopened.claim(job);
    require(next.series == plan.series && next.seed == plan.seed && next.index == plan.index + 1
                && report.find(mode == Case::lost_reply ? "\"uncertain\":1}" : "\"uncertain\":0}")
                       != std::string::npos, "reopen changed prefix or uncertain intent");
}
} // namespace

int main() try {
    const auto dir = fs::temp_directory_path() /
        ("neuro-gb202-control-" + std::to_string(steady_clock::now().time_since_epoch().count()));
    require(fs::create_directory(dir), "create test directory");
    struct Cleanup {
        fs::path path;
        ~Cleanup() { std::error_code ec; fs::remove_all(path, ec); }
    } cleanup{dir};
    check(dir / "build", Stage::before_proof, Case::normal);
    check(dir / "verify", Stage::after_proof, Case::lost_reply);
    check(dir / "cancel", Stage::before_proof, Case::invalidated);
    check(dir / "fault", Stage::after_proof, Case::fault);
    std::cout << "CPU control: 4 pauses, 2 verified hits, 1 uncertain reply, 1 cancellation, 1 fault\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
