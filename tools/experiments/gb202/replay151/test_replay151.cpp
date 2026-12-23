// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"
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

enum class Reason { fresh_hold, stop, channel, ttl, replacement };
enum class Policy { fleet_boolean, typed_verdict };
struct Case { Reason reason; Policy policy; };
struct Outcome {
    Status status;
    unsigned replays;
    bool panel_available, suspended, current, hold_ack, work_ack;
};

struct Evidence { bool hold = false, work = false; };
Evidence drain_evidence(const std::string& text, std::uint64_t expected_tiles) {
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
        if (seq != 3) continue;
        evidence.hold = true;
        if (tiles == expected_tiles && generation == worker_generation && admitted > 0
                && admitted <= submit && submit <= done && done <= seen && seen <= ack)
            evidence.work = true;
    }
    return evidence;
}

Outcome exercise(const Case& test) {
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
    bool panel_after = true, second_issued = false, scanning = true;
    steady_clock::time_point begin;
    const auto results = coordinator.run_batch(ticket, pearl_golden::fixed_seed, 0, 2,
        [&](std::uint32_t count, const NextPanel& next) {
            require(count == 2 && next(), "issued panel missing");
            begin = gate.begin_panel();
            switch (test.reason) {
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
            scanning = false;
            return std::vector<int>{0};
        },
        [&](const fullk::Input& input) {
            ++replays;
            return deferred_hit(input);
        },
        [&] {
            if (scanning) return !stop.load() && gate.panel_available();
            if (!coordinator.current(ticket)) return false;
            if (test.policy == Policy::fleet_boolean)
                return !stop.load() && gate.panel_available();
            // Model the proposed API: new-issue admission is already closed;
            // only a fresh, live HOLD permits finishing the issued panel.
            return test.reason == Reason::fresh_hold;
        });
    require(!second_issued, "a new panel was issued after refusal");
    gate.finish(begin);
    if (!results.empty() && results[0].status == Status::found) {
        tiles.store(fullk::tile_count(value.shape));
        gate.confirm_attempt(true);
    } else {
        gate.discard_panels();
    }
    const auto evidence = drain_evidence(storage.str(), fullk::tile_count(value.shape));
    return {results[0].status, replays, panel_after, compute_suspended(),
            coordinator.current(ticket), evidence.hold, evidence.work};
}

void hard_refusal(Reason reason) {
    const auto result = exercise({reason, Policy::typed_verdict});
    require(result.status == Status::cancelled && result.replays == 0 && !result.work_ack,
            "hard refusal allowed replay or successful drain");
    require(!result.suspended, "hard refusal unexpectedly required cooperative suspension");
}

} // namespace

int main() try {
    const auto fleet = exercise({Reason::fresh_hold, Policy::fleet_boolean});
    require(fleet.status == Status::cancelled && fleet.replays == 0 && !fleet.work_ack,
            "FLEET HOLD unexpectedly preserved the hit");
    require(!fleet.panel_available && !fleet.suspended && fleet.current && fleet.hold_ack,
            "FLEET HOLD did not reach the independent-flags/NDRAIN2 boundary");

    const auto hold = exercise({Reason::fresh_hold, Policy::typed_verdict});
    require(hold.status == Status::found && hold.replays == 1 && hold.work_ack,
            "explicit fresh HOLD did not complete replay and work NDRAIN2");
    require(!hold.panel_available && !hold.suspended && hold.current,
            "typed HOLD did not preserve the independent-flags boundary");

    hard_refusal(Reason::stop);
    hard_refusal(Reason::channel);
    hard_refusal(Reason::ttl);
    const auto replaced = exercise({Reason::replacement, Policy::typed_verdict});
    require(replaced.status == Status::cancelled && replaced.replays == 0
            && !replaced.work_ack && !replaced.current && !replaced.suspended,
            "replacement allowed replay or retained the old ticket");

    std::cout << "PASS REPLAY151: fresh HOLD replay+work NDRAIN2; STOP/EOF/TTL/replacement stay closed\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "REPLAY151: " << error.what() << '\n';
    return 1;
}
