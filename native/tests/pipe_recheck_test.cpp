// SPDX-License-Identifier: MIT
// One synchronous issuer. Stop wait at the next ACK, without timing the poll interval.
#include "neuro/inference_gate.hpp"
#include <cstdlib>
#include <iostream>
#include <sstream>
#include <unistd.h>

namespace {
using namespace std::chrono;
using Time = steady_clock::time_point;
constexpr std::uint64_t grid = 61440;
const std::string generation(32, 'c');

void require(bool ok, const char* message) {
    if (!ok) {
        std::cerr << message << '\n';
        std::exit(2);
    }
}

std::int64_t ns(Time at) {
    return duration_cast<nanoseconds>(at.time_since_epoch()).count();
}

struct Capture : std::stringbuf {
    std::atomic<bool> stop{false};
    bool armed = false;
    int sync() override {
        if (armed) stop.store(true);
        return 0;
    }
    std::istringstream take() {
        const auto text = str();
        require(!text.empty() && text.find('\n') == text.size() - 1, "expected one complete event");
        str("");
        return std::istringstream(text);
    }
    void resume(int seq, Time done, Time prior) {
        auto row = take();
        std::string tag, extra;
        int n;
        std::int64_t finish, admit, prev;
        require(bool(row >> tag >> n >> finish >> admit >> prev) && !(row >> extra) &&
                tag == "NRESUME1" && n == seq && prev == ns(prior) &&
                prev <= admit && admit <= finish && finish == ns(done), "wrong first completion");
    }
    void hold(int seq, Time begin, Time done, std::uint64_t tiles) {
        auto row = take();
        std::string tag, worker, extra;
        int n;
        std::int64_t seen, admit, submit, finish, ack;
        std::uint64_t count;
        require(bool(row >> tag >> n >> seen >> admit >> submit >> finish >> ack >> count >> worker)
                && !(row >> extra) && tag == "NDRAIN2" && n == seq && worker == generation &&
                count == tiles && submit == ns(begin) && finish == ns(done) &&
                admit <= submit && submit <= finish && finish <= seen && seen <= ack,
                "wrong HOLD accounting");
    }
};
} // namespace

int main() {
    int fd[2];
    require(::pipe(fd) == 0, "pipe");
    const auto send = [&](int seq, int rate) {
        const auto now = duration_cast<milliseconds>(system_clock::now().time_since_epoch());
        const auto line = "NIF1 " + std::to_string(now.count()) + " " + std::to_string(seq)
                        + " " + std::to_string(rate) + (seq == 1 ? " 1\n" : " 0\n");
        require(::write(fd[1], line.data(), line.size()) == ssize_t(line.size()), "write");
    };
    Capture log;
    std::ostream events(&log);
    std::atomic<int> state{-2};
    std::atomic<std::uint64_t> tiles{0};
    neuro::host::InferenceGate gate({}, state, nullptr, &events, fd[0], &tiles, generation);
    send(1, 0);
    require(!gate.admit_prepared() && state == 0, "initial HOLD");
    log.hold(1, {}, {}, 0);
    send(2, 1000);
    require(gate.admit_prepared(), "initial grant");
    auto begin = gate.begin_compute();
    send(3, 0); // queued during a short callback
    const auto first = gate.finish(begin);
    gate.confirm_attempt(false);
    log.resume(2, first, {});
    require(state == 1000 && gate.control_deadline(Time::max()) == Time{},
            "miss must invalidate the cached poll without acknowledging early");
    tiles += grid; // run_miner accounts a miss after confirmation and before the next wait
    log.armed = true;
    require(!gate.wait(log.stop) && log.stop.load() && state == 0, "wait allowed another claim");
    log.hold(3, begin, first, grid);
    log.armed = false;
    log.stop.store(false);

    // One uninterrupted grant allows two completions but only one resume event.
    send(4, 1000);
    require(gate.admit_prepared(), "resume");
    const auto second = gate.finish(gate.begin_compute());
    gate.confirm_attempt();
    tiles += grid;
    log.resume(4, second, first);
    require(gate.wait(log.stop) && gate.admit_prepared(), "lost continuous grant");
    begin = gate.begin_compute();
    const auto third = gate.finish(begin);
    gate.confirm_attempt();
    tiles += grid;
    require(log.str().empty() && gate.wait(log.stop), "duplicate resume or lost grant");
    send(5, 0); // arrived after wait, before final admission
    require(!gate.admit_prepared() && state == 0, "late revocation missed");
    log.hold(5, begin, third, 3 * grid);

    send(6, 1000);
    require(gate.admit_prepared(), "last grant");
    begin = gate.begin_compute();
    require(::close(fd[1]) == 0, "close writer");
    const auto last = gate.finish(begin);
    gate.confirm_attempt();
    tiles += grid;
    log.resume(6, last, third);
    require(!gate.permitted() && state == -1, "cached grant survived EOF");
    auto closed = log.take();
    std::string tag, status, extra;
    std::int64_t stamp;
    require(bool(closed >> tag >> status >> stamp) && !(closed >> extra) && tag == "NPIPE1" &&
            status == "CLOSED" && stamp >= ns(last) && !gate.admit_prepared() && log.str().empty(),
            "missing or repeated EOF");
    ::close(fd[0]);
    std::cout << "Linux NIF1 miss recheck controls passed\n";
}
