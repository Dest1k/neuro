// SPDX-License-Identifier: MIT
// Adapted from Kimi's REPLAY151 fixture at 861cbf5.
#include "drain.hpp"
#include "neuro/inference_gate.hpp"
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"

#include <atomic>
#include <chrono>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <unistd.h>

namespace {
using namespace neuro;
using namespace neuro::host;
using namespace std::chrono;
const std::string worker_generation(32, 'd');

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

Job job() {
    Job value;
    value.job_id = "replay151";
    value.connection = 7;
    value.cert_version = 3;
    value.shape = {128, 128};
    value.header = pearl_golden::fixed_header;
    value.target.fill(0xff);
    value.target[0] = value.target[1] = 0;
    value.target[2] = 0x1f;
    return value;
}

fullk::Result deferred_hit(const fullk::Input& input) {
    pearl::PreparedInput prepared;
    prepared.noisy.shape = input.shape;
    prepared.noisy.bt_resident_stamp = input.bt_resident_stamp;
    prepared.signal_stamp = input.signal_stamp;
    prepared.signal_attempt = input.signal_attempt;
    prepared.a_noise_seed = input.a_noise_seed;
    pearl::fuse_noisy_a(prepared);
    auto result = fullk::reference(prepared.noisy);
    result.jackpot_evaluated = result.jackpot_hit = true;
    result.jackpot_row = result.jackpot_col = 0;
    return result;
}

struct Control {
    int fd[2]{-1, -1};
    Control() { require(::pipe(fd) == 0, "control pipe"); }
    ~Control() {
        if (fd[0] >= 0) ::close(fd[0]);
        if (fd[1] >= 0) ::close(fd[1]);
    }
    void send(int seq, int duty, bool trim = false) const {
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        const auto line = "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
                        + " " + std::to_string(duty) + (seq == 1 || trim ? " 1\n" : " 0\n");
        require(::write(fd[1], line.data(), line.size()) == static_cast<ssize_t>(line.size()),
                "control write failed");
    }
    void close_writer() {
        require(::close(fd[1]) == 0, "control close failed");
        fd[1] = -1;
    }
};

enum class Reason { fresh_hold, stop, channel, ttl, replacement,
                    renewal_hold, hold_trim, hold_eof, hold_stop, bad_order,
                    mid_eof, mid_stop, mid_replace, mid_trim, mid_expiry,
                    late_stop, late_replace };

struct Outcome {
    Status status;
    unsigned replays;
    bool panel_available, suspended, current, hold_ack, work_ack;
};

struct Evidence { bool hold = false, work = false; };
Evidence drain_evidence(const std::string& text, std::uint64_t expected_tiles, int expected_seq) {
    Evidence evidence;
    std::istringstream lines(text);
    std::string line;
    while (std::getline(lines, line)) {
        std::istringstream input(line);
        std::string tag, generation;
        int seq;
        std::int64_t seen, admitted, submit, done, ack;
        std::uint64_t tiles;
        if (!(input >> tag) || tag != "NDRAIN2") continue;
        require(bool(input >> seq >> seen >> admitted >> submit >> done >> ack >> tiles >> generation),
                "malformed NDRAIN2 record");
        require(seq == expected_seq && !evidence.hold, "wrong or duplicate HOLD");
        evidence.hold = true;
        if (tiles == expected_tiles && generation == worker_generation && admitted > 0
                && admitted <= submit && submit <= done && done <= seen && seen <= ack)
            evidence.work = true;
    }
    return evidence;
}

Outcome exercise(Reason reason) {
    Control control;
    std::stringbuf storage;
    std::ostream events(&storage);
    std::atomic<int> duty{-1};
    std::atomic<std::uint64_t> tiles{0};
    InferenceGate gate({}, duty, nullptr, &events, control.fd[0], &tiles, worker_generation);
    control.send(1, 0);
    control.send(2, 1000);
    std::atomic<bool> stop{false};
    require(gate.wait(stop) && !compute_suspended(), "initial grant was not admitted");
    storage.str(std::string{});
    events.clear();

    const auto value = job();
    Coordinator coordinator;
    const auto ticket = coordinator.publish(value);
    unsigned replays = 0;
    bool panel_after = true, second_issued = false;
    ScanDrain drain(gate, stop);
    const auto current = [&] { return coordinator.current(ticket); };
    steady_clock::time_point begin;
    const auto results = coordinator.run_batch(ticket, pearl_golden::fixed_seed, 0, 2,
        [&](std::uint32_t count, const NextPanel& next) {
            require(count == 2 && next(), "issued panel missing");
            begin = gate.begin_panel();
            switch (reason) {
                case Reason::hold_stop: control.send(3, 0); stop.store(true); break;
                case Reason::hold_eof: control.send(3, 0); control.close_writer(); break;
                case Reason::hold_trim: control.send(3, 0); control.send(4, 0, true); break;
                case Reason::bad_order: control.send(4, 0); break;
                case Reason::renewal_hold: control.send(3, 1000); control.send(4, 0); break;
                case Reason::mid_stop:
                case Reason::mid_eof:
                case Reason::mid_replace:
                case Reason::mid_trim:
                case Reason::mid_expiry:
                case Reason::late_stop:
                case Reason::late_replace:
                case Reason::fresh_hold:
                    control.send(3, 0);
                    break;
                case Reason::stop:
                    stop.store(true);
                    break;
                case Reason::channel:
                    control.close_writer();
                    break;
                case Reason::ttl:
                    std::this_thread::sleep_for(milliseconds(375));
                    break;
                case Reason::replacement:
                    coordinator.invalidate();
                    break;
            }
            panel_after = gate.panel_available();
            second_issued = next() != nullptr;
            drain.returned();
            return std::vector<int>{0};
        },
        [&](const fullk::Input& input) {
            require(storage.str().empty(), "event before replay");
            ++replays;
            if (reason == Reason::mid_stop) stop.store(true);
            if (reason == Reason::mid_eof) control.close_writer();
            if (reason == Reason::mid_replace) coordinator.invalidate();
            if (reason == Reason::mid_trim) control.send(4, 0, true);
            if (reason == Reason::mid_expiry) std::this_thread::sleep_for(milliseconds(375));
            return deferred_hit(input);
        },
        [&] { return drain.available(current); });
    require(storage.str().empty(), "premature event");
    require(!second_issued, "a new panel was issued after refusal");
    gate.finish(begin);
    require(results.size() == 2, "wrong result count");
    const bool ready = drain.finish(current);
    if (reason == Reason::late_stop || reason == Reason::late_replace) {
        require(ready && storage.str().empty(), "late withdrawal must follow a clean drain");
        if (reason == Reason::late_stop) stop.store(true);
        else coordinator.invalidate();
    }
    if (ready && results[0].status == Status::found) {
        tiles.store(fullk::tile_count(value.shape));
        gate.confirm_attempt(true);
    }
    const auto evidence = drain_evidence(storage.str(), fullk::tile_count(value.shape),
                                         reason == Reason::renewal_hold ? 4 : 3);
    if (reason == Reason::late_stop)
        require(stop.load() && !gate.panel_available(), "late stop lost or panel admitted");
    if (reason == Reason::late_replace) {
        // NDRAIN2 reports the completed work. It cannot authorize submission.
        bool sent = false;
        const bool committed = coordinator.commit(results[0], [&](const Share&) {
            sent = true;
            return true;
        });
        require(!current() && !committed && !sent, "obsolete ticket reached the sink");
    }
    return {results[0].status, replays, panel_after, compute_suspended(),
            coordinator.current(ticket), evidence.hold, evidence.work};
}

} // namespace

int main() try {
    for (auto r : {Reason::fresh_hold, Reason::renewal_hold}) {
        auto result = exercise(r);
        require(!result.panel_available && !result.suspended && result.current &&
                result.status == Status::found && result.replays == 1 && result.work_ack,
                "fresh hold did not preserve the winner");
    }
    for (auto r : {Reason::stop, Reason::channel, Reason::ttl, Reason::replacement,
                   Reason::hold_trim, Reason::hold_eof, Reason::hold_stop, Reason::bad_order}) {
        auto result = exercise(r);
        require(!result.replays && !result.hold_ack && result.status == Status::cancelled,
                "replay on hard refusal");
    }
    for (auto r : {Reason::mid_stop, Reason::mid_eof, Reason::mid_replace,
                   Reason::mid_trim, Reason::mid_expiry}) {
        auto result = exercise(r);
        require(result.replays == 1 && !result.hold_ack, "ACK after mid-replay refusal");
    }
    for (auto r : {Reason::late_stop, Reason::late_replace}) {
        auto result = exercise(r);
        require(!result.panel_available && result.status == Status::found &&
                result.replays == 1 && result.work_ack, "drained work lost its HOLD receipt");
    }
    std::cout << "DRAIN157 PASS 2 warm holds, 8 hard refusals, 5 mid-replay and 2 late withdrawals\n";
} catch (const std::exception& e) {
    std::cerr << "DRAIN157: " << e.what() << '\n';
    return 1;
}
