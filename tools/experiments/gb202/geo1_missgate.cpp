// SPDX-License-Identifier: MIT
#include "geo1_miss_fixture.hpp"

namespace {
enum class Mode { control, delayed, after };
constexpr char after_error[] = "missgate: injected after finish";

// One run at a time. The compute thread owns the completion trace. The
// runner performs final cleanup only after the network thread has joined.
struct Trace {
    Owner* owner = nullptr;
    MinerLedger* ledger = nullptr;
    Mode mode = Mode::control;
    std::thread::id runner, compute;
    int computes = 0, entries = 0, returns = 0, injections = 0;
    std::int64_t callback_mark = 0, miss_entry = 0, miss_return = 0;
    std::int64_t wrapper_exit = 0, cancel_entry = 0;
    std::vector<bool> disconnects;
};
Trace trace;

class Capture final : public std::stringbuf {
public:
    Capture(EngineStats& stats, std::atomic<bool>& stop, LocalPool& pool)
        : stats_(stats), stop_(stop), pool_(pool) {}
    std::vector<Event> frames;
private:
    int sync() override {
        const auto stamp = ns();
        frames.push_back({str(), stamp, stats_.attempts.load(), stats_.misses.load(),
                          stats_.tiles.load(), stats_.cancelled.load(), trace.computes});
        str("");
        // End the fixture even for a malformed third frame. Verification is
        // performed on the complete bytes and snapshots only after join.
        if (frames.size() >= 3) {
            stop_.store(true);
            pool_.wake_receive();
        }
        return 0;
    }
    EngineStats& stats_;
    std::atomic<bool>& stop_;
    LocalPool& pool_;
};

std::int64_t verify_events(const Owner& owner, const std::vector<Event>& frames,
                           std::int64_t expected_tiles) {
    const bool after = trace.mode == Mode::after;
    const auto tiles = verify_frames(owner, frames, expected_tiles, trace.callback_mark,
                                     after, trace.wrapper_exit, trace.cancel_entry);
    const auto& hold = owner.messages[2];
    require(frames[1].sync <= trace.miss_entry && trace.miss_entry <= hold.before &&
            hold.after <= trace.miss_return && trace.miss_return <= trace.wrapper_exit,
            "HOLD outside ledger finish");
    return tiles;
}

// Exercise the observer on copies after joining. Mutate the text alone to
// make sure the engine's intact counters cannot stand in for the wire fields.
void check_observer(const Owner& owner, const std::vector<Event>& frames, std::int64_t tiles) {
    auto reject_copy = [&](std::vector<Event> copy) {
        try { verify_events(owner, copy, tiles); }
        catch (const std::runtime_error&) { return; }
        throw std::runtime_error("invalid control evidence accepted");
    };
    auto changed = [&](std::size_t field, const char* replacement) {
        auto copy = frames;
        auto& line = copy.back().line;
        std::size_t start = 0;
        for (std::size_t i = 0; i < field; ++i) start = line.find(' ', start) + 1;
        line.replace(start, line.find_first_of(" \n", start) - start, replacement);
        reject_copy(std::move(copy));
    };
    changed(1, "1");  // initial HOLD sequence
    changed(2, "0");  // seen before HOLD publication
    changed(5, "0");  // done disagrees with resume
    changed(7, "0");  // missing accounted tiles
    changed(8, "ffffffffffffffffffffffffffffffff");
    auto extra = frames;
    extra.back().line.insert(extra.back().line.size() - 1, " extra");
    reject_copy(std::move(extra));
    auto duplicate = frames;
    duplicate.push_back(frames.back());
    reject_copy(std::move(duplicate));
}

} // namespace

using neuro::host::AttemptOutcome;
extern "C" void __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    void* self, std::uint64_t series, std::uint32_t index, AttemptOutcome outcome);
extern "C" void __real__ZN5neuro4host11MinerLedger15lose_connectionEm(
    void* self, std::uint64_t connection);

extern "C" void __wrap__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    void* self, std::uint64_t series, std::uint32_t index, AttemptOutcome outcome) {
    const bool miss = index == 0 && outcome == AttemptOutcome::miss;
    require(trace.ledger == self && series == 1 && trace.compute == std::this_thread::get_id() &&
            ((miss && trace.entries == 0) || (index == 1 && outcome == AttemptOutcome::cancelled &&
                                               trace.entries == 1 && trace.returns == 1)),
            "unexpected finish transition or caller");
    ++trace.entries;
    if (miss) {
        trace.miss_entry = ns();
        trace.owner->publish(3, 0);
    } else {
        trace.cancel_entry = ns();
    }
    __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(self, series, index, outcome);
    ++trace.returns;
    if (!miss) return;
    trace.miss_return = ns();
    // Cross the gate's 3 ms poll interval without changing the engine clock
    // or the grant. This synthetic delay is never a latency measurement.
    if (trace.mode == Mode::delayed) std::this_thread::sleep_for(8ms);
    trace.wrapper_exit = ns();
    if (trace.mode == Mode::after) {
        ++trace.injections;
        throw std::runtime_error(after_error);
    }
}

extern "C" void __wrap__ZN5neuro4host11MinerLedger15lose_connectionEm(
    void* self, std::uint64_t connection) {
    require(trace.ledger == self && connection == 1, "wrong disconnect epoch");
    __real__ZN5neuro4host11MinerLedger15lose_connectionEm(self, connection);
    trace.disconnects.push_back(trace.runner == std::this_thread::get_id());
}

namespace {

std::string run_case(const fs::path& root, int cols, Mode mode) {
    const bool after = mode == Mode::after;
    const auto label = std::to_string(cols) +
                       (after ? "-after" : mode == Mode::delayed ? "-delayed" : "-control");
    const auto path = root / (label + ".ledger");
    const std::int64_t expected_tiles = cols == 5120 ? 61440 : 72192;
    std::uint32_t next_index = 0;
    std::ostringstream out;
    {
        Owner owner;
        LocalPool pool;
        pool.push(notify());
        Coordinator coordinator;
        MinerLedger ledger(path, "geo1-missgate");
        trace = {};
        trace.owner = &owner;
        trace.ledger = &ledger;
        trace.mode = mode;
        EngineStats stats;
        std::atomic<bool> stop{false};
        Capture capture(stats, stop, pool);
        std::ostream events(&capture);
        InferenceGate gate({}, stats.inference_duty, nullptr, &events, owner.fd[0],
                           &stats.tiles, generation);
        const auto options = miss_options(gate, cols, 2);
        require(!options.scan_batch, label + ": sequential C requires no batch backend");
        const auto compute = [&](const fullk::Input& input) {
            trace.compute = std::this_thread::get_id();
            require(++trace.computes == 1 && input.shape.rows == 1536 && input.shape.cols == cols &&
                    input.signal_attempt == 0, label + ": unexpected next compute or wrong input");
            auto result = synthetic_miss();
            trace.callback_mark = ns(); // Last in-callback mark. The gate stamps done after return.
            return result;
        };
        owner.publish(1, 0);
        auto worker = std::async(std::launch::async, [&] {
            trace.runner = std::this_thread::get_id();
            run_miner(coordinator, ledger, pool, compute, options, stop, stats);
        });
        StopOnExit cleanup{stop, pool};
        require(wait_until([&] {
            return stats.jobs.load() == 1 && stats.inference_duty.load() == 0 && !stats.fatal.load();
        }), label + ": initial private HOLD was not observed");
        owner.publish(2, 1000);
        require(wait_until([&] { return stop.load(); }), label + ": no drain or failure");
        require(worker.wait_for(10s) == std::future_status::ready, label + ": worker timeout");
        worker.get();

        require(owner.next.load() == 4 && trace.computes == 1 && events.good() &&
                capture.str().empty(), label + ": command, callback or output failure");
        const auto ack_tiles = verify_events(owner, capture.frames, expected_tiles);
        if (!after) check_observer(owner, capture.frames, expected_tiles);
        const auto cancelled = stats.cancelled.load();
        require(cancelled <= 1 && (!cancelled || mode == Mode::control) &&
                bool(trace.cancel_entry) == bool(cancelled) &&
                trace.entries == 1 + static_cast<int>(cancelled) && trace.returns == trace.entries &&
                trace.injections == int(after), label + ": wrong finish trace");
        require(stats.attempts == std::uint64_t(!after) && stats.misses == stats.attempts.load() &&
                stats.tiles == static_cast<std::uint64_t>(ack_tiles) && stats.jobs == 1 &&
                stats.connections == 1 && !stats.found && !stats.submits && !pool.submissions &&
                !stats.accepted && !stats.rejected && !stats.stale && !stats.unknown &&
                !stats.unmatched_responses && !stats.duplicates, label + ": wrong engine totals");
        require(stats.inference_duty == (after ? 1000 : 0) && stats.fatal == after &&
                stats.errors == std::uint64_t(after) &&
                stats.last_error == (after ? after_error : std::string()),
                label + ": duty, fatal flag or original error differs");
        const std::vector<bool> expected = after ? std::vector<bool>{false}
                                                : std::vector<bool>{false, true};
        require(trace.disconnects == expected, label + ": network or final cleanup differs");
        next_index = 1 + static_cast<std::uint32_t>(cancelled);
        check_prefix(ledger, next_index);
        // Test the live transition before reopen can convert running into
        // interrupted. Do not send these deliberate refusals through the tap.
        for (std::uint32_t i = 0; i < next_index; ++i) {
            reject(ledger, "miner ledger: invalid attempt completion transition", [&] {
                __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
                    &ledger, 1, i, AttemptOutcome::miss);
            });
        }
        check_prefix(ledger, next_index);
        out << std::boolalpha << "{\"case\":\"" << label << "\",\"finish_entries\":" << trace.entries
            << ",\"finish_returns\":" << trace.returns << ",\"computes\":" << trace.computes
            << ",\"attempts\":" << stats.attempts << ",\"misses\":" << stats.misses
            << ",\"tiles\":" << stats.tiles << ",\"ack_count\":" << capture.frames.size() - 2
            << ",\"ack_tiles\":" << ack_tiles << ",\"resume_count\":1,\"duty\":" << stats.inference_duty
            << ",\"fatal\":" << stats.fatal.load() << ",\"last_error\":\"" << stats.last_error << "\""
            << ",\"errors\":" << stats.errors << ",\"lose_calls\":" << trace.disconnects.size()
            << ",\"final_cleanup\":" << bool(trace.disconnects.back()) << ",\"run_returned\":true"
            << ",\"submits\":" << stats.submits << ",\"connections\":" << stats.connections
            << ",\"cancelled\":" << cancelled;
    }

    MinerLedger reopened(path, "geo1-missgate");
    append_recovery(out, reopened, cols, next_index, label);
    return out.str();
}
} // namespace

int main() {
    try {
        TemporaryDirectory temporary;
        std::vector<std::string> records;
        for (const int cols : {5120, 6016})
            for (const auto mode : {Mode::control, Mode::after, Mode::delayed})
                records.push_back(run_case(temporary.root, cols, mode));
        std::cout << R"({"schema":"neuro.geo1_missgate.v2","status":"pass","observations":[)";
        for (std::size_t i = 0; i < records.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << records[i];
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_missgate: " << error.what() << '\n';
        return 1;
    }
}
