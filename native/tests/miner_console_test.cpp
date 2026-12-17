// SPDX-License-Identifier: MIT
#include "neuro/miner_console.hpp"
#include <cmath>
#include <iostream>
#include <stdexcept>

namespace {
void require(bool v) {
    if (!v) throw std::runtime_error("console contract");
}
}
int main() {
    using namespace neuro;
    static_assert(ui::power_watts(5300000, 175000) == -1);
    static_assert(ui::power_watts(5300000, 0) == -1);
    static_assert(ui::power_watts(176500, 175000) == 177);
    static_assert(ui::power_watts(64500, 0) == 65);
    ui::Monitor ui({"prl-eu.kryptex.network:8048", "GPU 0 NVIDIA GeForce RTX 5080 Laptop GPU",
                    "", true, 1024, 1024});
    host::EngineStats stats;
    stats.phase = "переподключение";
    stats.retry_ms = 1000;
    stats.last_error = "tls handshake timed out";
    ui.sample(stats, 0, false, {});
    require(ui.log_line().find("Нет ответа") != std::string::npos);
    stats.last_error.clear();
    stats.jobs = 1;
    stats.difficulty = 2097152;
    stats.connections = 1;
    stats.phase = "счёт";
    stats.job_id = "job\x1b[2J\n";
    for (unsigned i = 1; i <= 32; ++i) {
        stats.attempts = i * 200;
        stats.tiles = i * 200ull * 8192;
        ui.sample(stats, i * .5, false, {83, 61, 110, 3412, 16384});
    }
    require(std::abs(ui.tera_macs() - 1.7179869184) < 1.e-8);
    require(ui.log_line().find("Нет ответа") == std::string::npos);
    require(ui.log_line().find("2097152") != std::string::npos);
    require(ui.log_line().find("61 °C") != std::string::npos);
    bool estimate = false;
    for (const auto& line : ui.lines(80, 24, false))
        if (line.find("~87.4 мин") != std::string::npos) estimate = true;
    require(estimate);
    for (int w : {1, 25, 55, 56, 70, 72, 73, 79, 96, 128}) {
        for (int h : {1, 9, 14, 15, 20, 24, 50}) {
            const auto view = ui.lines(w, h, false);
            require(!view.empty() && int(view.size()) <= h);
            for (const auto& line : view) {
                int cells = 0;
                for (auto c : line) {
                    require(static_cast<unsigned char>(c) >= 32);
                    if ((c & 0xc0) != 0x80) ++cells;
                }
                require(cells <= w);
            }
            if (h >= 15 && w >= 56) require(view.back().find("[Q]") != std::string::npos);
        }
    }
    require(ui.lines(80, 24, true)[0][0] == '\x1b');
    ui.sample(stats, 17, true, {});
    require(ui.tera_macs() == 0 && ui.log_line().find("ПАУЗА") != std::string::npos);
    ui.sample(stats, 45, false, {});
    require(ui.tera_macs() == 0);
    stats.found = stats.submits = stats.accepted = 1;
    ++stats.attempts;
    stats.tiles += 8192;
    ui.sample(stats, 46, false, {});
    require(ui.tera_macs() > 0 && ui.log_line().find("принято 1") != std::string::npos);
    for (auto& s : ui.lines(80, 24, false)) std::cout << s << '\n';
}
