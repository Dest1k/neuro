// SPDX-License-Identifier: MIT
#pragma once

#include "neuro/miner_engine.hpp"
#include "neuro/miner_telemetry.hpp"

#include <deque>
#include <string>
#include <vector>

namespace neuro::ui {

struct Display {
    std::string endpoint, device, pci_bus;
    bool tls = false;
    int rows = 0, cols = 0;
};

struct Sample {
    double time;
    std::uint64_t attempts, tiles;
};

class Monitor {
public:
    explicit Monitor(Display config);
    void sample(host::EngineStats& stats, double elapsed, bool paused, GpuMetrics gpu);
    std::vector<std::string> lines(int width, int height, bool color) const;
    std::string log_line() const;
    double tera_macs() const;
private:
    Display display;
    GpuMetrics sensors;
    std::deque<Sample> samples;
    std::deque<double> history;
    std::deque<std::string> events;
    std::string job, phase, problem, difficulty;
    std::uint64_t jobs = 0, connections = 0, found = 0, sent = 0, accepted = 0,
                  rejected = 0, stale = 0, unknown = 0, cancelled = 0;
    int retry_ms = 0;
    int duty = -2;
    bool paused = false;
    double job_since = 0;
    double expected_hashes = 0;
    double rate(bool tiles) const;
    std::string status() const;
};

void run_console(const Display& display, host::EngineStats& stats, std::atomic<bool>& stop,
                 int max_seconds, int max_attempts, const std::string& stop_path, bool progress = false);

} // namespace neuro::ui
