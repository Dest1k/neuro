// SPDX-License-Identifier: MIT
#include "neuro/miner_engine.hpp"
#include "geo1_ready_image.hpp"

#include <atomic>
#include <chrono>
#include <condition_variable>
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
#include <thread>
#include <vector>

namespace {
namespace fs = std::filesystem;
using namespace neuro;
using namespace neuro::host;
using namespace neuro::wire;
using namespace std::chrono_literals;

using namespace neuro::host::geo1;

int run_returns = 0;
int reopen_checks = 0;
int duplicate_rejections = 0;
int injected_before = 0;
int injected_after = 0;
std::vector<std::string> records;

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            const auto path = fs::temp_directory_path() /
                ("neuro-geo1-readyengine-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) { root = path; return; }
        }
        throw std::runtime_error("cannot allocate isolated engine journal directory");
    }
    ~TemporaryDirectory() { std::error_code error; fs::remove_all(root, error); }
};

enum class Injection { control, before, after };
// Only one run_miner at a time. Compute owns the finish trace, network
// owns disconnect until joined, and the runner performs final cleanup.
struct Trace {
    Injection mode = Injection::control;
    MinerLedger* ledger = nullptr;
    std::thread::id runner, network, compute;
    std::vector<std::uint32_t> entries, returns;
    std::vector<std::uint64_t> disconnections;
    std::vector<bool> final_cleanup;
    int target_hits = 0;
};
Trace trace;

std::string indices(const std::vector<std::uint32_t>& ids) {
    std::string result = "[";
    for (auto id : ids) {
        if (result.size() > 1) result += ',';
        result += std::to_string(id);
    }
    return result + ']';
}

constexpr char before_error[] = "readyengine: injected before finish";
constexpr char after_error[] = "readyengine: injected after finish";

class LocalPool final : public PoolTransport {
public:
    void connect() override {
        std::lock_guard<std::mutex> lock(mutex_);
        trace.network = std::this_thread::get_id();
        up_ = true;
    }

    bool only_authorized() const {
        return !up_ && sent_.size() == 1 &&
               sent_.front().find("\"method\":\"mining.authorize\"") != std::string::npos;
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
        sent_.push_back(text);
        if (text.find("\"method\":\"mining.authorize\"") != std::string::npos) {
            inbound_.push_back("{\"id\":1,\"result\":true,\"type\":\"v2\"}");
            cv_.notify_all();
        } else if (text.find("\"method\":\"mining.submit\"") != std::string::npos) {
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
    std::vector<std::string> sent_;
    bool up_ = false;
    bool wake_ = false;
};

// Read-only snapshot at scan entry and after the network thread has exited.
// Include the delimiter after each value (in particular, 4 must not match 40).
bool has_four_reservations(const MinerLedger& ledger) {
    return ledger.report_json().find(
        R"("jobs":1,"open":[{"job_id":"ready-engine","series":1,"next":4,"uncertain":0}])")
        != std::string::npos;
}

std::string notify() {
    std::string target(64, '0');
    target[5] = '8';
    return "{\"id\":null,\"method\":\"mining.notify\",\"params\":{\"job_id\":\"ready-engine\","
           "\"header\":\"" + std::string(152, 'a') + "\",\"target\":\"" + target +
           "\",\"cert_version\":3}}";
}

Job ledger_job(int cols) {
    Job job;
    job.job_id = "ready-engine";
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

struct Totals {
    int finish_entries = 0;
    int finish_returns = 0;
    int attempts = 0;
    std::uint64_t tiles = 0;
    int lose_calls = 0;
    int panels = 0;
};

Totals totals;

void run_case(const fs::path& root, int cols, Injection mode) {
    const auto label = std::to_string(cols) + (mode == Injection::control ? "-control" :
                       mode == Injection::before ? "-before" : "-after");
    const auto path = root / (label + ".ledger");
    trace = {};
    trace.mode = mode;
    const bool control = mode == Injection::control;
    const int expected_attempts = control ? 4 : 2;
    const int finished = control ? 4 : mode == Injection::before ? 2 : 3;
    std::string expected_error;
    std::string last_error;
    std::uint64_t attempts = 0;
    std::uint64_t misses = 0;
    std::uint64_t tiles = 0;
    std::uint64_t cancelled = 0;
    std::uint64_t submits = 0;
    std::uint64_t connections = 0;
    int scanned = 0;
    int scan_calls = 0;
    bool fatal = false;
    bool stopped = false;
    std::uint64_t errors = 0, unknown = 0;

    {
        LocalPool pool;
        pool.push(notify());
        Coordinator coordinator;
        MinerLedger ledger(path, "geo1-readyengine");
        trace.ledger = &ledger;
        EngineStats stats;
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
        options.result_queue_cap = 4;
        options.max_attempts = 4;
        options.defer_a_noise = true;
        options.reserve_group = true;
        int replay_calls = 0;
        options.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                                 const std::function<void()>&) {
            trace.compute = std::this_thread::get_id();
            require(++scan_calls == 1 && count == 4, label + ": not one batch of four");
            require(has_four_reservations(ledger), label + ": incomplete pre-scan reserve");
            std::vector<int> hits;
            for (std::uint32_t index = 0; index < count; ++index) {
                const auto* panel = next();
                require(panel && panel->shape.rows == 1536 && panel->shape.cols == cols &&
                        panel->signal_attempt == static_cast<std::uint32_t>(scanned),
                        label + ": scan received the wrong panel");
                ++scanned;
                hits.push_back(-1);
            }
            return hits;
        };
        const auto compute = [&](const fullk::Input&) {
            ++replay_calls;
            return synthetic_miss();
        };
        std::atomic<bool> stop{false};
        auto worker = std::async(std::launch::async, [&] {
            trace.runner = std::this_thread::get_id();
            run_miner(coordinator, ledger, pool, compute, options, stop, stats);
        });
        // No external stop on a passing path, including the capped control.
        // On timeout only, help the destructor join before reporting failure.
        if (worker.wait_for(10s) != std::future_status::ready) {
            stop.store(true);
            pool.wake_receive();
            throw std::runtime_error(label + ": engine did not exit independently");
        }
        worker.get();
        ++run_returns;
        require(replay_calls == 0, label + ": miss-only scan invoked winner replay");
        require(scanned == 4, label + ": batch did not fully scan four panels");

        require(pool.only_authorized(), label + ": transport activity beyond authorize");
        stopped = stop.load();
        errors = stats.errors.load();
        unknown = stats.unknown.load();
        require(stats.jobs == 1 && stats.duplicates == 0 && errors == (control ? 0u : 1u) &&
                stats.found == 0 && stats.accepted == 0 && stats.rejected == 0 &&
                stats.stale == 0 && unknown == 0 && stats.unmatched_responses == 0,
                label + ": unexpected job, error or share accounting");
        require(stopped == !control, label + ": wrong stop state");
        expected_error = mode == Injection::before ? before_error :
                         mode == Injection::after ? after_error : std::string();
        attempts = stats.attempts.load();
        misses = stats.misses.load();
        tiles = stats.tiles.load();
        cancelled = stats.cancelled.load();
        submits = stats.submits.load();
        connections = stats.connections.load();
        fatal = stats.fatal.load();
        {
            std::lock_guard<std::mutex> lock(stats.text_mu);
            last_error = stats.last_error;
        }
        const std::uint64_t tiles_per_panel = cols == 5120 ? 61440 : 72192;
        require(attempts == static_cast<std::uint64_t>(expected_attempts) &&
                misses == attempts && tiles == attempts * tiles_per_panel &&
                cancelled == 0 && submits == 0 && connections == 1,
                label + ": attempts, tiles or transport counters differ");
        require(fatal == (mode != Injection::control) && last_error == expected_error,
                label + ": fatal flag or original error differs: " + last_error);
        using Ids = std::vector<std::uint32_t>;
        const Ids all{0, 1, 2, 3};
        require(trace.entries == (control ? all : Ids{0, 1, 2}) &&
                trace.returns == Ids(all.begin(), all.begin() + finished),
                label + ": wrong finish prefix or retry");
        require(trace.target_hits == (control ? 0 : 1), label + ": incorrect injection count");
        require(trace.disconnections == std::vector<std::uint64_t>(control ? 2 : 1, 1) &&
                trace.final_cleanup == (control ? std::vector<bool>{false, true}
                                                : std::vector<bool>{false}),
                label + ": wrong disconnect epoch, caller or count");
        require(ledger.healthy() && ledger.connection() == 1, label + ": bad live ledger");
        require(has_four_reservations(ledger),
                label + ": live ledger prefix or network state differs");
    }

    // Before any new claim, inspect both sides of recovery by position.
    const auto closed = read_image(path, finished, ordinary, false);
    MinerLedger reopened(path, "geo1-readyengine");
    const auto recovered = read_image(path, finished, ordinary, true);
    require(reopened.healthy(), label + ": reopened ledger is unhealthy");
    const auto next = reopened.claim(ledger_job(cols), true, true);
    require(closed.seed == recovered.seed && recovered.seed == next.seed,
            label + ": series seed changed during recovery");
    require(next.series == 1 && next.index == 4,
            label + ": reopen did not continue the exact series prefix");
    require(has_four_reservations(reopened),
            label + ": ready exception became network uncertainty");
    std::vector<std::uint32_t> refused;
    const auto reject = [&](std::uint32_t index) {
        reject_repeat(reopened, next.series, index, true, false);
        refused.push_back(index);
        ++duplicate_rejections;
    };
    for (std::uint32_t index = 0; index < 4; ++index) reject(index);
    reopened.reserve_attempt(next.series, next.index, true);
    reject(next.index);
    require(refused == std::vector<std::uint32_t>{0, 1, 2, 3, 4}, label + ": rejection coverage");
    const auto following = reopened.claim(ledger_job(cols), true, true);
    require(following.series == 1 && following.index == 5 && following.seed == next.seed,
            label + ": continuation failed to advance exactly once");
    ++reopen_checks;

    totals.finish_entries += trace.entries.size();
    totals.finish_returns += trace.returns.size();
    totals.attempts += static_cast<int>(attempts);
    totals.tiles += tiles;
    totals.lose_calls += trace.disconnections.size();
    totals.panels += scanned;
    if (mode == Injection::before) ++injected_before;
    if (mode == Injection::after) ++injected_after;
    std::ostringstream out;
    out << "{\"case\":\"" << label << "\",\"finish_entries\":" << trace.entries.size()
        << ",\"finish_returns\":" << trace.returns.size() << ",\"attempts\":" << attempts
        << ",\"misses\":" << misses << ",\"tiles\":" << tiles << ",\"fatal\":"
        << (fatal ? "true" : "false") << ",\"last_error\":\"" << last_error
        << "\",\"lose_calls\":" << trace.disconnections.size() << ",\"run_returned\":true"
        << ",\"next_series\":" << next.series << ",\"next_index\":" << next.index
        << ",\"engine_stop\":" << (stopped ? "true" : "false")
        << ",\"errors\":" << errors << ",\"unknown\":" << unknown
        << ",\"final_cleanup\":" << (trace.final_cleanup.back() ? "true" : "false")
        << ",\"entered_indices\":" << indices(trace.entries)
        << ",\"returned_indices\":" << indices(trace.returns)
        << ",\"closed_miss\":" << closed.misses << ",\"closed_running\":" << closed.running
        << ",\"reopened_miss\":" << recovered.misses
        << ",\"interrupted\":" << recovered.interrupted << ",\"refused\":" << indices(refused)
        << ",\"following_index\":" << following.index
        << ",\"submits\":" << submits << ",\"cancelled\":" << cancelled << '}';
    records.push_back(out.str());
}

} // namespace

using neuro::host::AttemptOutcome;

extern "C" void __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    void* self, std::uint64_t series, std::uint32_t index, AttemptOutcome outcome);
extern "C" void __real__ZN5neuro4host11MinerLedger15lose_connectionEm(
    void* self, std::uint64_t connection);

extern "C" void __wrap__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(
    void* self, std::uint64_t series, std::uint32_t index, AttemptOutcome outcome) {
    trace.entries.push_back(index);
    if (self != trace.ledger || series != 1 || outcome != AttemptOutcome::miss ||
        std::this_thread::get_id() != trace.compute)
        throw std::runtime_error("unexpected ledger, series, outcome or finish caller");
    const auto mode = trace.mode;
    if (mode == Injection::before && index == 2 && outcome == AttemptOutcome::miss &&
        trace.target_hits++ == 0)
        throw std::runtime_error(before_error);
    __real__ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE(self, series, index, outcome);
    trace.returns.push_back(index);
    if (mode == Injection::after && index == 2 && outcome == AttemptOutcome::miss &&
        trace.target_hits++ == 0)
        throw std::runtime_error(after_error);
}

extern "C" void __wrap__ZN5neuro4host11MinerLedger15lose_connectionEm(
    void* self, std::uint64_t connection) {
    trace.disconnections.push_back(connection);
    const auto caller = std::this_thread::get_id();
    if (self != trace.ledger || (caller != trace.runner && caller != trace.network))
        throw std::runtime_error("unexpected disconnect ledger or caller");
    trace.final_cleanup.push_back(caller == trace.runner);
    __real__ZN5neuro4host11MinerLedger15lose_connectionEm(self, connection);
}

int main() {
    try {
        TemporaryDirectory temporary;
        for (const int cols : {5120, 6016})
            for (const auto mode : {Injection::control, Injection::before, Injection::after})
                run_case(temporary.root, cols, mode);
        require(records.size() == 6 && run_returns == 6 && reopen_checks == 6 &&
                duplicate_rejections == 30 && injected_before == 2 && injected_after == 2,
                "engine scenario, injection or recovery totals differ");
        require(totals.finish_entries == 20 && totals.finish_returns == 18 &&
                totals.attempts == 16 && totals.tiles == 1069056 && totals.lose_calls == 8 &&
                totals.panels == 24,
                "aggregate engine counters differ");
        std::cout << "{\"schema\":\"neuro.geo1_readyengine.v2\",\"status\":\"pass\",\"checks\":"
                  << checks << ",\"cases\":" << records.size() << ",\"finish_entries\":"
                  << totals.finish_entries << ",\"finish_returns\":" << totals.finish_returns
                  << ",\"attempts\":" << totals.attempts << ",\"tiles\":" << totals.tiles
                  << ",\"lose_calls\":" << totals.lose_calls << ",\"panels\":" << totals.panels
                  << ",\"run_returns\":" << run_returns << ",\"reopens\":" << reopen_checks
                  << ",\"duplicate_rejections\":" << duplicate_rejections
                  << ",\"injected_before\":" << injected_before << ",\"injected_after\":"
                  << injected_after << ",\"observations\":[";
        for (std::size_t i = 0; i < records.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << records[i];
        }
        std::cout << "]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_readyengine: " << error.what() << '\n';
        return 1;
    }
}
