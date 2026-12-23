// SPDX-License-Identifier: MIT
// Linux/libstdc++ only. Replace clock reads in this test executable, never on the host.
#include "neuro/inference_gate.hpp"
#include <iostream>
#include <sstream>
#include <stdexcept>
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
void require(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}
int reclaimed;
void drop() { ++reclaimed; }
std::string frame(int n, int duty, int trim = 0, int age = 0) {
    return "NIF1 " + std::to_string(wall - age) + " " + std::to_string(n) + " " +
           std::to_string(duty) + " " + std::to_string(trim) + "\n";
}
void check(const std::string& scenario) {
    int fd[2];
    require(::pipe(fd) == 0, "pipe");
    wall = 50000;
    mono = 10000;
    reclaimed = 0;
    std::ostringstream events;
    std::atomic<int> state{-1};
    std::atomic<std::uint64_t> tiles{0};
    auto send = [&](const std::string& s) {
        require(::write(fd[1], s.data(), s.size()) == ssize_t(s.size()), "write");
    };
    neuro::host::InferenceGate gate({}, state, drop, &events, fd[0], &tiles, std::string(32,'d'));
    send(frame(1, 0, 1));
    require(!gate.permitted(true) && reclaimed == 1, "initial hold");
    send(frame(2, 1000));
    require(gate.permitted(true) && gate.panel_available(), "initial grant");
    const auto start = gate.begin_panel();
    const auto before = events.str();
    mono += 10;
    wall += 10;
    if (scenario == "fresh") send(frame(3, 1000));
    else if (scenario == "at349") { mono += 339; wall += 339; send(frame(3, 1000)); }
    else if (scenario == "gap") { mono += 340; wall += 340; send(frame(3, 1000)); }
    else if (scenario == "mono") { mono += 340; send(frame(3, 1000)); }
    else if (scenario == "wall") wall += 340;
    else if (scenario == "rollback") wall -= 11;
    else if (scenario == "trim") send(frame(3, 1000) + frame(4, 0, 1) + frame(5, 1000));
    else if (scenario == "hold") send(frame(3, 1000) + frame(4, 0));
    else if (scenario == "rate") send(frame(3, 500));
    else if (scenario == "skip") send(frame(4, 1000));
    else if (scenario == "partial") send("NIF1 5");
    else if (scenario == "eof") { send(frame(3, 1000)); ::close(fd[1]); fd[1] = -1; }
    else if (scenario == "burst") send(frame(3, 1000) + frame(4, 1000));
    else if (scenario == "later") { send(frame(3, 1000)); gate.panel_available(); send(frame(4, 0)); }
    else require(scenario == "quiet", "unknown case");
    const bool issue = gate.panel_available();
    require(events.str() == before && reclaimed == 1, "early ack or reclaim");
    ++mono;
    ++wall;
    gate.finish(start);
    tiles.store(480);
    gate.confirm_attempt(true);
    if (scenario == "trim" || scenario == "hold" || scenario == "later") {
        const auto text = events.str().substr(before.size());
        const auto pos = text.find("NDRAIN2 4 ");
        require(pos != std::string::npos && text.find("NDRAIN2", pos + 1) == std::string::npos &&
                text.find(" 480 ", pos) != std::string::npos && state == 0, "missing or reordered HOLD");
        require(reclaimed == 1 + (scenario == "trim"), "wrong release");
        if (scenario == "trim") require(gate.permitted(true), "grant after HOLD");
    }
    if (scenario == "rate") require(state == 500, "rate change");
    if (scenario == "eof" || scenario == "skip" || scenario == "partial")
        require(state == -1, "bad input");
    ::close(fd[0]);
    if (fd[1] >= 0) ::close(fd[1]);
    std::cout << scenario << '=' << issue << '\n';
}
}
int main() {
    for (auto s : {"quiet","fresh","at349","gap","mono","wall","rollback","hold","trim",
                   "later","rate","skip","partial","eof","burst"})
        check(s);
}
