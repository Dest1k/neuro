// SPDX-License-Identifier: MIT
#include "neuro/inference_gate.hpp"
#include "neuro/miner_engine.hpp"

#include <array>
#include <atomic>
#include <charconv>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdint>
#include <deque>
#include <filesystem>
#include <future>
#include <iostream>
#include <mutex>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using namespace neuro;
using namespace neuro::host;
using namespace neuro::wire;
using namespace std::chrono_literals;

enum class Mode { control, delayed, after };
constexpr char generation[] = "0123456789abcdef0123456789abcdef";
constexpr char after_error[] = "missgate: injected after finish";

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

std::int64_t ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            const auto path = fs::temp_directory_path() /
                ("neuro-geo1-missgate-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) { root = path; return; }
        }
        throw std::runtime_error("cannot allocate isolated missgate journal directory");
    }
    ~TemporaryDirectory() { std::error_code error; fs::remove_all(root, error); }
};

struct Owner {
    struct Message {
        char text[100]{};
        std::int64_t before = 0;
        std::int64_t after = 0;
    };
    int fd[2];
    std::atomic<unsigned> next{1};
    Message messages[3]{};
    Owner() { require(pipe(fd) == 0, "private control pipe"); }
    ~Owner() { close(fd[0]); close(fd[1]); }
    void publish(unsigned sequence, int duty) {
        require(sequence >= 1 && sequence <= 3 && next.fetch_add(1) == sequence,
                "control publication order");
        auto& message = messages[sequence - 1];
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        const int size = std::snprintf(message.text, sizeof message.text, "NIF1 %lld %u %d %d\n",
                                       static_cast<long long>(ms), sequence, duty, int(sequence == 1));
        require(size > 0 && static_cast<std::size_t>(size) < sizeof message.text,
                "control frame size");
        message.before = ns();
        const auto written = ::write(fd[1], message.text, static_cast<std::size_t>(size));
        message.after = ns();
        require(written == size, "control pipe write");
    }
};

class LocalPool final : public PoolTransport {
public:
    int submissions = 0;
    void connect() override {
        std::lock_guard<std::mutex> lock(mutex_);
        up_ = true;
    }
    void close() noexcept override {
        std::lock_guard<std::mutex> lock(mutex_);
        up_ = false;
        inbound_.clear();
        cv_.notify_all();
    }
    void send_line(std::string_view line) override {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!up_) throw std::runtime_error("local transport is closed");
        std::string text(line);
        if (text.empty() || text.back() != '\n') text.push_back('\n');
        if (text.find("\"method\":\"mining.authorize\"") != std::string::npos) {
            inbound_.push_back("{\"id\":1,\"result\":true,\"type\":\"v2\"}");
            cv_.notify_all();
        } else if (text.find("\"method\":\"mining.submit\"") != std::string::npos) {
            ++submissions;
            throw std::runtime_error("miss-only experiment submitted a share");
        }
    }
    std::optional<std::string> recv_line(int timeout_ms) override {
        std::unique_lock<std::mutex> lock(mutex_);
        if (!up_) throw std::runtime_error("local transport is closed");
        if (inbound_.empty() && timeout_ms > 0)
            cv_.wait_for(lock, std::chrono::milliseconds(timeout_ms), [&] {
                return wake_ || !inbound_.empty() || !up_;
            });
        wake_ = false;
        if (!up_) throw std::runtime_error("local transport is closed");
        if (inbound_.empty()) return std::nullopt;
        auto line = std::move(inbound_.front());
        inbound_.pop_front();
        return line;
    }
    void wake_receive() noexcept override {
        std::lock_guard<std::mutex> lock(mutex_);
        wake_ = true;
        cv_.notify_all();
    }
    void push(std::string line) {
        std::lock_guard<std::mutex> lock(mutex_);
        inbound_.push_back(std::move(line));
        cv_.notify_all();
    }
private:
    std::mutex mutex_;
    std::condition_variable cv_;
    std::deque<std::string> inbound_;
    bool up_ = false;
    bool wake_ = false;
};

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

struct Event {
    std::string line;
    std::int64_t sync;
    std::uint64_t attempts, misses, tiles, cancelled;
    int computes;
};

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

template<std::size_t N>
std::array<std::int64_t, N> fields(std::string_view text, std::string_view prefix,
                                   std::string_view suffix) {
    require(text.substr(0, prefix.size()) == prefix, "wrong event type or sequence");
    text.remove_prefix(prefix.size());
    std::array<std::int64_t, N> values{};
    for (auto& value : values) {
        require(text.size() > 1 && text[0] == ' ' && text[1] >= '0' && text[1] <= '9',
                "expected unsigned decimal event field");
        text.remove_prefix(1);
        const auto result = std::from_chars(text.data(), text.data() + text.size(), value);
        require(result.ec == std::errc{} && (text.front() != '0' || result.ptr == text.data() + 1),
                "invalid event number");
        text.remove_prefix(result.ptr - text.data());
    }
    require(text == suffix, "wrong generation, trailing data or incomplete line");
    return values;
}

std::int64_t verify_events(const Owner& owner, const std::vector<Event>& frames,
                           std::int64_t expected_tiles) {
    const bool after = trace.mode == Mode::after;
    require(frames.size() == (after ? 2u : 3u), "wrong number of event writes");
    const auto suffix = std::string(" ") + generation + "\n";
    const auto& initial = frames[0];
    const auto [first_seen, a0, s0, d0, first_ack, tiles0] =
        fields<6>(initial.line, "NDRAIN2 1", suffix);
    require(!a0 && !s0 && !d0 && !tiles0 && !initial.computes && !initial.tiles &&
            !initial.attempts && !initial.misses && !initial.cancelled &&
            owner.messages[0].before <= first_seen && first_seen <= first_ack &&
            first_ack <= initial.sync && initial.sync <= owner.messages[1].before,
            "initial pause did not precede the grant");
    const auto& resume = frames[1];
    const auto [done, admitted, previous] = fields<3>(resume.line, "NRESUME1 2", "\n");
    const auto& hold = owner.messages[2];
    require(previous == 0 && resume.computes == 1 && !resume.attempts && !resume.tiles &&
            !resume.misses && !resume.cancelled && owner.messages[1].before <= admitted &&
            admitted <= trace.callback_mark && trace.callback_mark <= done &&
            done <= resume.sync && resume.sync <= trace.miss_entry &&
            trace.miss_entry <= hold.before && hold.before <= hold.after &&
            hold.after <= trace.miss_return && trace.miss_return <= trace.wrapper_exit,
            "resume, callback completion or HOLD order differs");
    if (after) return 0;
    const auto& drain = frames[2];
    const auto [seen, admit, submit, complete, ack, tiles] =
        fields<6>(drain.line, "NDRAIN2 3", suffix);
    require(admit == admitted && complete == done && admitted <= submit &&
            submit <= trace.callback_mark && trace.wrapper_exit <= seen && seen <= ack &&
            ack <= drain.sync && (!trace.cancel_entry || drain.sync <= trace.cancel_entry),
            "drain did not identify this completion in order");
    require(tiles == expected_tiles && drain.tiles == static_cast<std::uint64_t>(tiles) &&
            drain.attempts == 1 && drain.misses == 1 && drain.computes == 1 && !drain.cancelled,
            "wire tiles or counters at drain differ");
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

std::string notify() {
    std::string target(64, '0');
    target[5] = '8';
    return "{\"id\":null,\"method\":\"mining.notify\",\"params\":{\"job_id\":\"miss-gate\","
           "\"header\":\"" + std::string(152, 'a') + "\",\"target\":\"" + target +
           "\",\"cert_version\":3}}";
}

Job ledger_job(int cols) {
    Job job;
    job.job_id = "miss-gate";
    for (std::size_t i = 0; i < job.header.size(); ++i) job.header[i] = 0xaa;
    job.target[2] = 0x08;
    job.cert_version = 3;
    job.shape = {1536, cols};
    job.connection = 1;
    job.gzip = true;
    return job;
}

fullk::Result synthetic_miss() {
    fullk::Result result;
    result.jackpot_evaluated = true;
    result.jackpot_hit = false;
    return result;
}

template<typename F>
bool wait_until(F&& ready) {
    const auto deadline = std::chrono::steady_clock::now() + 10s;
    while (std::chrono::steady_clock::now() < deadline) {
        if (ready()) return true;
        std::this_thread::sleep_for(2ms);
    }
    return ready();
}

struct StopOnExit {
    std::atomic<bool>& stop;
    LocalPool& pool;
    ~StopOnExit() { stop.store(true); pool.wake_receive(); }
};

void check_prefix(const MinerLedger& ledger, std::uint32_t next) {
    const auto suffix = std::string(R"("connection":1,"jobs":1,"open":[{"job_id":"miss-gate","series":1,"next":)") +
                        std::to_string(next) + R"(,"uncertain":0}]})";
    const auto report = ledger.report_json();
    require(ledger.healthy() && report.size() >= suffix.size() &&
            report.compare(report.size() - suffix.size(), suffix.size(), suffix) == 0,
            "wrong exact prefix or network state");
}

template<class Action>
void reject(MinerLedger& ledger, const char* reason, Action action) {
    try { action(); }
    catch (const std::runtime_error& error) {
        require(ledger.healthy() && std::string(error.what()) == reason, "wrong ledger refusal");
        return;
    }
    throw std::runtime_error("repeated ledger transition accepted");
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
        EngineOptions options;
        options.shape = {1536, cols};
        options.pool_host = "local";
        options.wallet = "wallet";
        options.worker = "rig";
        options.recv_timeout_ms = 5;
        options.authorize_timeout_ms = 1000;
        options.first_job_timeout_ms = 2000;
        options.ack_timeout_ms = 1000;
        options.reconnect_min_ms = 5;
        options.reconnect_max_ms = 20;
        options.max_attempts = 2;
        options.defer_a_noise = true;
        options.reserve_group = true;
        options.gate = &gate;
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
    check_prefix(reopened, next_index);
    const auto next = reopened.claim(ledger_job(cols), true, false);
    require(next.series == 1 && next.index == next_index, label + ": wrong continuation");
    const auto reject_old = [&](std::uint32_t i) {
        reject(reopened, "miner ledger: attempt is already consumed, skipped or exhausted",
               [&] { reopened.reserve_attempt(next.series, i, true); });
    };
    for (std::uint32_t i = 0; i < next_index; ++i) reject_old(i);
    reopened.reserve_attempt(next.series, next.index, true);
    reject_old(next.index);
    check_prefix(reopened, next_index + 1);
    const auto following = reopened.claim(ledger_job(cols), true, false);
    require(following.series == 1 && following.index == next_index + 1, "wrong following claim");
    out << ",\"next_series\":" << next.series << ",\"next_index\":" << next.index
        << ",\"following_index\":" << following.index << ",\"duplicate_rejections\":"
        << next_index + 1 << '}';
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
