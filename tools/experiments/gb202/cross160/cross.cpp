// SPDX-License-Identifier: MIT
// Linux/libstdc++ only. Build/link with --wrap for both clocks, as test_gate.cpp.
#include "neuro/inference_gate.hpp"

#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unistd.h>

using namespace std::chrono;
static long long wall, mono;
extern "C" steady_clock::time_point __wrap__ZNSt6chrono3_V212steady_clock3nowEv() {
    return steady_clock::time_point(milliseconds(mono));
}
extern "C" system_clock::time_point __wrap__ZNSt6chrono3_V212system_clock3nowEv() {
    return system_clock::time_point(milliseconds(wall));
}

namespace {

using neuro::host::InferenceGate;
using neuro::host::Replay;

void require(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

int reclaimed = 0;
void drop() { ++reclaimed; }

std::string frame(int n, int duty, int trim = 0, int age = 0) {
    return "NIF1 " + std::to_string(wall - age) + " " + std::to_string(n) + " " +
           std::to_string(duty) + " " + std::to_string(trim) + "\n";
}

void advance(long long ms) {
    wall += ms;
    mono += ms;
}

int ndrain2_number(const std::string& text) {
    std::istringstream lines(text);
    std::string line;
    int found = -1;
    while (std::getline(lines, line)) {
        std::istringstream input(line);
        std::string tag;
        int seq = 0;
        if (input >> tag && tag == "NDRAIN2") {
            std::int64_t seen, admitted, submit, done, ack;
            std::uint64_t tiles;
            std::string generation, extra;
            require(bool(input >> seq >> seen >> admitted >> submit >> done >> ack
                               >> tiles >> generation) && !(input >> extra), "malformed NDRAIN2");
            require(admitted > 0 && admitted <= submit && submit <= done &&
                    done <= seen && seen <= ack, "out-of-order ACK");
            require(tiles == 480 && generation == std::string(32, 'd'),
                    "wrong work count or worker generation");
            require(found == -1, "duplicate NDRAIN2");
            found = seq;
        }
    }
    require(found != -1, "missing NDRAIN2");
    return found;
}

struct Fixture {
    int fd[2]{-1, -1};
    std::ostringstream events;
    std::atomic<int> state{-1};
    std::atomic<std::uint64_t> tiles{0};
    std::unique_ptr<InferenceGate> gate;
    std::string before;
    steady_clock::time_point start;

    Fixture() {
        wall = 50000;
        mono = 10000;
        reclaimed = 0;
        require(::pipe(fd) == 0, "pipe");
        try {
            gate = std::make_unique<InferenceGate>(
                std::filesystem::path{}, state, drop, &events, fd[0], &tiles,
                std::string(32, 'd'));
        } catch (...) {
            ::close(fd[0]);
            ::close(fd[1]);
            fd[0] = fd[1] = -1;
            throw;
        }
        send(frame(1, 0, 1));
        require(!gate->permitted(true) && reclaimed == 1, "initial hold");
        send(frame(2, 1000));
        require(gate->permitted(true) && gate->full_duty(), "initial grant");
        require(gate->panel_available(), "initial panel");
        start = gate->begin_panel();
        before = events.str();
    }

    ~Fixture() {
        if (fd[0] >= 0) ::close(fd[0]);
        if (fd[1] >= 0) ::close(fd[1]);
    }

    void confirm() {
        gate->finish(start);
        require(events.str() == before && reclaimed == 1 && state.load() == 1000,
                "finish published before confirmation");
        tiles.store(480);
        gate->confirm_attempt(true);
    }

    void send(const std::string& data) const {
        require(::write(fd[1], data.data(), data.size()) ==
                    static_cast<ssize_t>(data.size()), "write");
    }
};

struct Deadlines {
    long long wall;
    long long mono;
};

// One full, single-record renewal is accepted during the same active panel
// group. Then a fresh HOLD arrives. Return the seq=3 lease deadline, which must
// be measured from the accepted renewal, not from the original grant.
Deadlines arm_renew_then_hold(Fixture& fixture) {
    require(fixture.gate->panel_available(), "no panel before renewal");
    advance(10);
    const auto renew_wall = wall;
    const auto renew_mono = mono;
    fixture.send(frame(3, 1000));
    require(fixture.gate->panel_available(), "single full renewal not accepted");
    require(fixture.gate->panel_available(), "issuance stopped after renewal");
    require(fixture.events.str() == fixture.before && reclaimed == 1,
            "renewal caused early ACK/reclaim");

    advance(10);
    fixture.send(frame(4, 0));
    require(!fixture.gate->panel_available(), "fresh HOLD still admitted a panel");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
                fixture.state.load() == 1000,
            "HOLD caused early ACK/reclaim/duty before confirm");
    return {renew_wall + 350, renew_mono + 350};
}

// The status check itself must not consume the HOLD or publish an ACK.
// Confirmation before the new deadline is allowed and must ACK HOLD seq=4.
void check_renew_then_hold_ack() {
    Fixture fixture;
    const auto deadline = arm_renew_then_hold(fixture);

    wall = deadline.wall - 1;
    mono = deadline.mono - 1;
    require(fixture.gate->replay_status() == Replay::warm_hold,
            "replay not allowed before the new deadline");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
                fixture.state.load() == 1000,
            "replay_status caused early ACK/reclaim/duty");

    fixture.confirm();
    require(fixture.state.load() == 0, "HOLD was not acknowledged as pause");
    require(reclaimed == 1, "non-trim HOLD reclaimed early");
    const auto after = fixture.events.str().substr(fixture.before.size());
    require(ndrain2_number(after) == 4, "ACK number is not the HOLD sequence");
    std::cout << "renew_hold_ack=ok ack=4\n";
}

// At exactly the accepted renewal's deadline, replay is no longer permitted,
// even though the HOLD itself was written only ten milliseconds after seq=3.
void check_renew_hold_deadline(bool wall_due, bool mono_due) {
    Fixture fixture;
    const auto deadline = arm_renew_then_hold(fixture);

    wall = deadline.wall - 1;
    mono = deadline.mono - 1;
    require(fixture.gate->replay_status() == Replay::warm_hold,
            "replay not allowed just before the new deadline");
    require(fixture.events.str() == fixture.before && reclaimed == 1,
            "early ACK/reclaim during replay status before deadline");

    if (wall_due) ++wall;
    if (mono_due) ++mono;
    require(fixture.gate->replay_status() == Replay::expired,
            "replay survived exactly to the new deadline");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
                fixture.state.load() == 1000,
            "replay_status at deadline caused early ACK/reclaim/duty");
    std::cout << "renew_hold_deadline=expired wall_due=" << wall_due
              << " mono_due=" << mono_due << '\n';
}

// A HOLD carrying trim keeps the scan/non-replay classification: status says
// trim, does not consume it, and no reclaim or ACK occurs before confirmation.
void check_trim_hold() {
    Fixture fixture;
    advance(10);
    fixture.send(frame(3, 0, 1));
    require(!fixture.gate->panel_available(), "trim HOLD admitted a panel");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
                fixture.state.load() == 1000,
            "trim HOLD caused early ACK/reclaim/duty");

    require(fixture.gate->replay_status() == Replay::trim,
            "HOLD trim was not reported as trim");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
                fixture.state.load() == 1000,
            "trim status caused early ACK/reclaim/duty");

    fixture.confirm();
    require(reclaimed == 2, "trim did not reclaim only at confirmation");
    require(fixture.state.load() == 0, "trim HOLD was not acknowledged");
    const auto after = fixture.events.str().substr(fixture.before.size());
    require(ndrain2_number(after) == 3, "trim ACK number is not seq=3");
    std::cout << "trim_hold=ok ack=3\n";
}

// One write containing GRANT seq=3 and HOLD seq=4 is a multi-record read.
// continue_panel must leave both records queued and issue no panel; the new
// replay lookup sees the suffix as a warm HOLD without consuming or ACKing it.
// Later confirmation consumes both and acknowledges the HOLD, seq=4.
void check_single_write_grant_hold() {
    Fixture fixture;
    advance(10);
    fixture.send(frame(3, 1000) + frame(4, 0));
    require(!fixture.gate->panel_available(),
            "single write GRANT+HOLD admitted a panel");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
                fixture.state.load() == 1000,
            "mixed write caused early ACK/reclaim/duty");

    require(fixture.gate->replay_status() == Replay::warm_hold,
            "queued GRANT+HOLD is not visible as warm HOLD");
    require(fixture.events.str() == fixture.before && reclaimed == 1,
            "replay status consumed/ACKed mixed queue");
    require(!fixture.gate->panel_available(),
            "mixed queue was consumed by replay_status");

    fixture.confirm();
    require(fixture.state.load() == 0, "mixed HOLD was not acknowledged");
    require(reclaimed == 1, "non-trim mixed HOLD reclaimed early");
    const auto after = fixture.events.str().substr(fixture.before.size());
    require(ndrain2_number(after) == 4, "mixed ACK number is not seq=4");
    std::cout << "single_write_grant_hold=ok ack=4\n";
}

// A combined read must not silently adopt the first grant. At the initial
// deadline both new frames are only 340 ms old, yet the scan must stop.
void check_queued_deadline() {
    Fixture fixture;
    advance(10);
    fixture.send(frame(3, 1000) + frame(4, 0));
    require(!fixture.gate->panel_available(), "panel during queued HOLD");
    advance(339);
    require(fixture.gate->replay_status() == Replay::warm_hold, "HOLD lost before expiry");
    advance(1);
    require(fixture.gate->replay_status() == Replay::expired, "mixed read extended grant");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
            fixture.state.load() == 1000, "queued suffix published prematurely");
    std::cout << "single_write_original_deadline=expired\n";
}

// Contrast: the same fresh, zero-age full renewal, but offered only after the
// original seq=2 lease has lapsed. It must not bridge the lapse for a panel or
// for replay, even though the incoming frame itself is fresh.
void check_renewal_after_lapse() {
    Fixture fixture;
    require(fixture.gate->panel_available(), "no active panel before lapse");
    advance(351);
    fixture.send(frame(3, 1000));
    require(!fixture.gate->panel_available(), "renewal bridged the lease lapse");
    require(fixture.gate->replay_status() == Replay::expired,
            "late renewal permitted replay after lapse");
    require(fixture.events.str() == fixture.before && reclaimed == 1 &&
                fixture.state.load() == 1000,
            "late renewal caused early ACK/reclaim/duty");
    std::cout << "renewal_after_lapse=expired\n";
}

}  // namespace

int main() try {
    check_renew_then_hold_ack();
    check_renew_hold_deadline(true, true);
    check_renew_hold_deadline(true, false);
    check_renew_hold_deadline(false, true);
    check_trim_hold();
    check_single_write_grant_hold();
    check_queued_deadline();
    check_renewal_after_lapse();
    std::cout << "CROSS160 PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "CROSS160: " << error.what() << '\n';
    return 1;
}
