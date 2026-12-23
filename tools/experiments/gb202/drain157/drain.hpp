// SPDX-License-Identifier: MIT
#pragma once
#include "neuro/compute_suspend.hpp"
#include "neuro/inference_gate.hpp"
#include <atomic>
#include <optional>

namespace neuro::host {
// One per synchronous run_batch invocation, with no ready sink. The scanner
// has to return before the same callback can admit a winner for replay.
class ScanDrain {
    InferenceGate& gate;
    const std::atomic<bool>& stop;
    std::optional<ComputeLease> lease;
    bool scanned = false, replayed = false, rejected = false;

    template<class Current>
    bool live(Current current) {
        if (stop.load() || !current() || compute_suspended()) return false;
        const auto status = gate.replay_status();
        return (status == Replay::granted || status == Replay::warm_hold)
            && !stop.load() && current() && !compute_suspended();
    }
public:
    ScanDrain(InferenceGate& g, const std::atomic<bool>& s) : gate(g), stop(s) {
        lease.emplace(true);
    }

    template<class Current>
    bool available(Current current) {
        if (rejected || !lease || !*lease) return false;
        if (!scanned) return !stop.load() && !compute_suspended() && gate.panel_available();
        replayed = true;
        if (!live(current)) rejected = true;
        return !rejected;
    }
    void returned() { scanned = true; }

    // Invoke after run_batch and gate.finish, before publishing tiles and ACK.
    // The existing gate rechecks its channel and HOLD at the actual ACK.
    template<class Current>
    bool finish(Current current) {
        lease.reset();
        return !rejected && (!replayed || live(current));
    }
};
} // namespace neuro::host
