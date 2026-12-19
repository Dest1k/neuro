// SPDX-License-Identifier: MIT
// Local output failure after a settled miss. No socket, device or live journal.
#include "geo1_miss_fixture.hpp"

namespace {
enum class Flush { success, throws, returns_error };

// Only the sequential issuer touches the trace while run_miner is live.
struct Trace {
    Owner& owner;
    MinerLedger& ledger;
    bool after;
    int computes = 0;
    std::uint32_t reserves = 0;
    std::int64_t callback_mark = 0;
    std::int64_t second_reserved = 0;
};
Trace* active = nullptr;

class Capture final : public std::stringbuf {
public:
    Capture(Trace& t, EngineStats& stats, Flush mode)
        : trace_(t), stats_(stats), mode_(mode) {}
    std::vector<Event> attempts;
    std::vector<std::string> written;
    std::atomic<bool> target_written{false};
    int injected = 0;
    int duty_at_sync = -2;
    std::uint32_t reserves_at_sync = 0;

private:
    int sync() override {
        const auto stamp = ns();
        const auto line = str();
        str("");
        attempts.push_back({line, stamp, stats_.attempts.load(), stats_.misses.load(),
                            stats_.tiles.load(), stats_.cancelled.load(), trace_.computes});
        const bool target = line.rfind("NDRAIN2 3 ", 0) == 0;
        if (target) {
            duty_at_sync = stats_.inference_duty.load();
            reserves_at_sync = trace_.reserves;
            if (mode_ != Flush::success) {
                ++injected;
                if (mode_ == Flush::throws) throw std::runtime_error("injected sync failure");
                return -1;
            }
        }
        // Only a successful local flush reaches this sink. No external delivery is implied.
        if (std::stringbuf::sync() != 0) return -1;
        written.push_back(line);
        if (target) target_written.store(true);
        if (!trace_.after && line.rfind("NRESUME1 2 ", 0) == 0) {
            trace_.owner.publish(3, 0);
            // Expire the cached 3 ms poll before the next gate.wait. The observed
            // reserve count, not the delay, determines whether this branch passed.
            std::this_thread::sleep_for(5ms);
        }
        return 0;
    }

    Trace& trace_;
    EngineStats& stats_;
    Flush mode_;
};
} // namespace

extern "C" void __real__ZN5neuro4host11MinerLedger15reserve_attemptEmjb(
    void*, std::uint64_t, std::uint32_t, bool);

extern "C" void __wrap__ZN5neuro4host11MinerLedger15reserve_attemptEmjb(
    void* self, std::uint64_t series, std::uint32_t index, bool grouped) {
    __real__ZN5neuro4host11MinerLedger15reserve_attemptEmjb(self, series, index, grouped);
    if (!active) return; // Reopen checks use the ordinary ledger.
    auto& t = *active;
    require(self == &t.ledger && grouped && series == 1 && index == t.reserves,
            "unexpected reservation");
    if (++t.reserves == 2 && t.after) {
        t.second_reserved = ns();
        t.owner.publish(3, 0);
    }
}

namespace {
std::string run_case(const fs::path& root, int cols, bool after, Flush mode) {
    const bool fail = mode != Flush::success;
    const auto kind = !fail ? "success" : mode == Flush::throws ? "throw" : "return-error";
    const auto label = std::to_string(cols) + (after ? "-after-" : "-before-") + kind;
    const auto path = root / (label + ".ledger");
    const auto next_index = after ? 2u : 1u;
    std::ostringstream out;
    {
        Owner owner;
        LocalPool pool;
        pool.push(notify());
        Coordinator coordinator;
        MinerLedger ledger(path, "geo1-ackfail");
        Trace trace{owner, ledger, after};
        active = &trace;
        struct Reset { ~Reset() { active = nullptr; } } reset;
        EngineStats stats;
        std::atomic<bool> stop{false};
        Capture capture(trace, stats, mode);
        std::ostream events(&capture);
        InferenceGate gate({}, stats.inference_duty, nullptr, &events, owner.fd[0],
                           &stats.tiles, generation);
        const auto options = miss_options(gate, cols, 3);
        require(!options.scan_batch, label + ": sequential C only");
        const auto compute = [&](const fullk::Input& input) {
            require(++trace.computes == 1 && trace.reserves == 1 &&
                    input.shape.rows == 1536 && input.shape.cols == cols &&
                    input.signal_attempt == 0, label + ": unexpected Compute");
            auto result = synthetic_miss();
            trace.callback_mark = ns();
            return result;
        };
        owner.publish(1, 0);
        auto worker = std::async(std::launch::async, [&] {
            run_miner(coordinator, ledger, pool, compute, options, stop, stats);
        });
        StopOnExit cleanup{stop, pool};
        require(wait_until([&] {
            return stats.jobs.load() == 1 && stats.inference_duty.load() == 0 && !stats.fatal.load();
        }), label + ": initial HOLD not acknowledged");
        owner.publish(2, 1000);
        if (!fail) {
            require(wait_until([&] {
                return capture.target_written.load() && stats.inference_duty.load() == 0 &&
                       (!after || stats.cancelled.load() == 1);
            }), label + ": no successful third flush");
            stop.store(true);
            pool.wake_receive();
        }
        // In the failure cases the worker must stop on its own.
        require(worker.wait_for(10s) == std::future_status::ready, label + ": worker timeout");
        worker.get();

        const auto tiles = verify_frames(owner, capture.attempts, cols == 5120 ? 61440 : 72192,
                                         trace.callback_mark);
        // A complete set of fields alone must not satisfy the line check.
        auto cut = capture.attempts;
        cut.back().line.pop_back();
        bool rejected = false;
        try { verify_frames(owner, cut, tiles, trace.callback_mark); }
        catch (const std::runtime_error&) { rejected = true; }
        require(rejected, label + ": incomplete ACK passed the observer");
        const auto& target = capture.attempts.back();
        require(owner.next.load() == 4 && trace.computes == 1 && trace.reserves == next_index &&
                capture.reserves_at_sync == next_index && capture.duty_at_sync == 1000 &&
                (after ? (capture.attempts[1].sync <= trace.second_reserved &&
                          trace.second_reserved <= owner.messages[2].before)
                       : trace.second_reserved == 0), label + ": wrong HOLD boundary");
        require(capture.str().empty() && events.bad() == fail && events.good() == !fail &&
                capture.injected == int(fail) && capture.target_written.load() == !fail &&
                capture.written.size() == (fail ? 2u : 3u), label + ": wrong flush outcome");
        for (std::size_t i = 0; i < capture.written.size(); ++i)
            require(capture.written[i] == capture.attempts[i].line, label + ": changed write");
        const auto expected_error = !fail ? "" : after
            ? "launch admission failed: drain event write failed" : "drain event write failed";
        require(stop.load() && stats.fatal == fail && stats.errors == std::uint64_t(fail) &&
                stats.last_error == expected_error && stats.inference_duty == (fail ? 1000 : 0),
                label + ": wrong stop, duty or error: " + stats.last_error);
        require(stats.attempts == 1 && stats.misses == 1 && stats.tiles == target.tiles &&
                stats.cancelled == std::uint64_t(after && !fail) && stats.jobs == 1 &&
                stats.connections == 1 && !stats.found && !stats.submits && !pool.submissions &&
                !stats.accepted && !stats.rejected && !stats.stale && !stats.unknown &&
                !stats.unmatched_responses && !stats.duplicates, label + ": wrong counters");
        // A restart converts running slots to interrupted. Check settlement before closing.
        check_prefix(ledger, next_index);
        for (std::uint32_t i = 0; i < next_index; ++i) {
            reject(ledger, "miner ledger: invalid attempt completion transition",
                   [&] { ledger.finish(1, i, AttemptOutcome::miss); });
        }
        check_prefix(ledger, next_index);
        out << std::boolalpha << "{\"case\":\"" << label << "\",\"target_flush_attempts\":"
            << capture.attempts.size() - 2
            << ",\"target_confirmed_writes\":" << capture.written.size() - 2
            << ",\"duty_at_sync\":" << capture.duty_at_sync
            << ",\"badbit\":" << events.bad() << ",\"injected\":" << capture.injected
            << ",\"target_attempts_stat\":" << target.attempts << ",\"target_tiles_stat\":" << target.tiles
            << ",\"target_tiles_line\":" << tiles << ",\"reserve_calls\":" << trace.reserves
            << ",\"computes\":" << trace.computes << ",\"attempts\":" << stats.attempts
            << ",\"misses\":" << stats.misses << ",\"tiles\":" << stats.tiles
            << ",\"cancelled\":" << stats.cancelled << ",\"submits\":" << stats.submits
            << ",\"fatal\":" << stats.fatal.load() << ",\"errors\":" << stats.errors
            << ",\"last_error\":\"" << stats.last_error << "\",\"duty\":" << stats.inference_duty
            << ",\"run_returned\":true";
    }
    MinerLedger reopened(path, "geo1-ackfail");
    append_recovery(out, reopened, cols, next_index, label);
    return out.str();
}
} // namespace

int main() {
    try {
        TemporaryDirectory temporary;
        std::vector<std::string> rows;
        for (int cols : {5120, 6016})
            for (bool after : {false, true})
                for (auto mode : {Flush::throws, Flush::returns_error, Flush::success})
                    rows.push_back(run_case(temporary.root, cols, after, mode));
        std::cout << "{\"schema\":\"neuro.geo1_ackfail.v2\",\"status\":\"pass\",\"observations\":[";
        for (std::size_t i = 0; i < rows.size(); ++i)
            std::cout << (i ? "," : "") << rows[i];
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_ackfail: " << error.what() << '\n';
        return 1;
    }
}
