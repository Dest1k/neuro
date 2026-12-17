// SPDX-License-Identifier: MIT
#include "neuro/inference_gate.hpp"
#include "neuro/compute_suspend.hpp"
#include <fstream>
#include <thread>
#include <iostream>
#include <stdexcept>

using namespace neuro::host;
using namespace std::chrono;
namespace {
int trims;
void release() noexcept { ++trims; }
void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
}
int main() {
    Heartbeat parser;
    for (const auto* invalid : {"", "NIF1 ", "NIF1 1 1 999 0", "NIF1 1 1 99 0\nbad",
                                "NIF1 7 1 1 0\n", "NIF1 1 1 2000 0\n", "NIF1 1 1 -1 0\n",
                                "NIF1 1 1 20 1\n", "NIF1 1 1 1 0\r\n", "NIF1 1 1 0 2\n"}) {
        const auto g = parser.accept(invalid, 5, 0);
        require(g.permille < 0 && g.release, "malformed frame did not fail closed");
    }
    const auto full = "NIF1 1000 9 1000 0\n";
    require(parser.accept(full, 1020, 100).permille == 1000, "fresh frame");
    require(parser.accept(full, 1349, 429).permille == 1000, "permit expired early");
    require(parser.accept(full, 1300, 430).permille < 0, "same timestamp renewed");
    require(parser.accept("NIF1 1250 9 400 0\n", 1300, 500).permille < 0, "mutated generation");
    require(parser.accept("NIF1 1200 1 1000 0\n", 1300, 500).permille < 0, "old writer");
    require(parser.accept("NIF1 1300 1 0 1\n", 1300, 510).permille == 0, "paused restart");
    require(parser.accept("NIF1 1300 2 402 0\n", 1300, 510).permille == 402, "adaptive permit");
    require(parser.accept("NIF1 1300 2 402 0\n", 1650, 512).permille < 0, "wall expiry");
    const auto path = std::filesystem::temp_directory_path() /
        ("neuro-nif-" + std::to_string(steady_clock::now().time_since_epoch().count()));
    auto write = [&](int generation, int rate, bool drop) {
        std::ofstream out(path, std::ios::binary);
        out << "NIF1 " << duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count()
            << ' ' << generation << ' ' << rate << ' ' << drop << '\n';
        out.close();
        require(bool(out), "write");
        std::this_thread::sleep_for(milliseconds(8));
    };
    set_compute_release_hook(release);
    std::atomic<int> state{-2};
    std::atomic<bool> stop{false};
    InferenceGate resident(path, state);
    require(!resident.permitted() && state == -1 && trims == 0, "resident startup");
    write(1, 1000, false);
    require(resident.permitted(), "resident grant");
    write(2, 0, true);
    require(!resident.permitted() && trims == 0, "ordinary pause freed resident buffers");
    suspend_compute(false);
    resume_compute();
    std::filesystem::remove(path);
    std::this_thread::sleep_for(milliseconds(6));
    require(!resident.permitted() && trims == 0, "lost signal freed resident buffers");

    InferenceGate gate(path, state, release);
    require(!gate.permitted() && state == -1 && trims == 1, "startup");
    write(1, 1000, false);
    require(gate.permitted() && state == 1000, "idle");
    write(2, 0, false);
    require(!gate.permitted() && state == 0 && trims == 1, "warm hold");
    write(3, 0, true);
    require(!gate.permitted() && trims == 2, "cold hold");
    suspend_compute();
    write(4, 100, false);
    require(gate.permitted() && state == 100 && compute_suspended(), "manual pause erased");
    resume_compute();
    require(gate.wait(stop), "resume");
    std::this_thread::sleep_for(milliseconds(2));
    gate.finish();
    const auto before = steady_clock::now();
    require(gate.wait(stop) && steady_clock::now() - before > milliseconds(5), "unpaced");
    std::filesystem::remove(path);
    std::this_thread::sleep_for(milliseconds(6));
    require(!gate.permitted() && state == -1 && trims == 4, "signal loss");
    std::thread stopper([&] { std::this_thread::sleep_for(milliseconds(10)); stop.store(true); });
    const auto admitted = gate.wait(stop);
    stopper.join();
    require(!admitted, "stuck during exit");
    set_compute_release_hook(nullptr);
    std::cout << "inference gate ok\n";
}
