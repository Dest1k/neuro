// SPDX-License-Identifier: MIT
#include "neuro/compute_suspend.hpp"
#include "neuro/attempt_profile.hpp"
#include "neuro/fullk.hpp"
#include "neuro/inference_gate.hpp"
#include "neuro/miner_engine.hpp"
#include "neuro/pearl_input.hpp"
#include "neuro/pool_session.hpp"
#include "neuro/pool_wire.hpp"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <mutex>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
using namespace neuro::wire;
std::size_t checks = 0;

void require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
    ++checks;
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            auto path = fs::temp_directory_path() / ("neuro-miner-engine-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) { root = std::move(path); return; }
        }
        throw std::runtime_error("cannot allocate temporary test directory");
    }
    ~TemporaryDirectory() { std::error_code error; fs::remove_all(root, error); }
};

std::string header_hex() { return std::string(152, 'a'); }
std::string miss_target() {
    std::string value(64, '0');
    value[5] = '8';
    return value;
}
std::string easy_target() { return std::string("00001f") + std::string(58, 'f'); }
std::string notify(const std::string& job, const std::string& target) {
    return "{\"id\":null,\"method\":\"mining.notify\",\"params\":{\"job_id\":\"" + job +
           "\",\"header\":\"" + header_hex() + "\",\"target\":\"" + target + "\",\"cert_version\":3}}";
}

enum class SubmitBurst { normal, replace, traffic };

class ScriptPool final : public PoolTransport {
public:
    void connect() override {
        std::lock_guard<std::mutex> lock(mu_);
        up_ = true;
    }
    void close() noexcept override {
        std::lock_guard<std::mutex> lock(mu_);
        up_ = false;
        inbound_.clear();
        cv_.notify_all();
    }
    void send_line(std::string_view line) override {
        std::lock_guard<std::mutex> lock(mu_);
        if (!up_) throw std::runtime_error("pool connection lost");
        std::string text(line);
        if (text.empty() || text.back() != '\n') text.push_back('\n');
        sent_.push_back(text);
        if (text.find("\"method\":\"mining.authorize\"") != std::string::npos) {
            inbound_.push_back("{\"id\":1,\"result\":true,\"type\":\"v2\"}");
            cv_.notify_all();
        } else if (fail_submit_) {
            fail_submit_ = false;
            throw std::runtime_error("send interrupted");
        } else if (next_ack_) {
            const auto id = std::to_string(next_ack_++);
            if (text.find("\"method\":\"mining.submit\"") == std::string::npos ||
                text.find("\"id\":" + id + ",") == std::string::npos)
                throw std::runtime_error("unexpected scripted submission");
            inbound_.push_back("{\"id\":" + id + ",\"result\":true}");
            // Simulate a burst longer than one window of outstanding requests.
            if (traffic_ && id == "2") {
                for (int i = 0; i < 64; ++i)
                    inbound_.push_back(R"({"id":null,"method":"mining.set_difficulty","params":[1000000]})");
            }
            if (traffic_ && id == "3") remaining_at_second_ = inbound_.size() - 1;
            // Both frames are readable before control returns to the miner.
            if (!replacement_.empty()) {
                inbound_.push_back(replacement_);
                replacement_.clear();
            }
            cv_.notify_all();
        }
    }
    std::optional<std::string> recv_line(int timeout_ms) override {
        std::unique_lock<std::mutex> lock(mu_);
        if (!up_) throw std::runtime_error("pool connection lost");
        if (fail_receives_ > 0) {
            --fail_receives_;
            throw std::runtime_error("connection lost");
        }
        if (inbound_.empty() && hold_idle_ && timeout_ms > 0) {
            held_ = true;
            cv_.notify_all();
            cv_.wait_for(lock, std::chrono::seconds(5), [&] { return !hold_idle_; });
            held_ = false;
            return std::nullopt;
        }
        if (inbound_.empty() && timeout_ms > 0) {
            receiving_ = true;
            cv_.notify_all();
            const bool signalled = cv_.wait_for(lock, std::chrono::milliseconds(timeout_ms), [&] {
                return wake_ || !inbound_.empty() || !up_ || fail_receives_ > 0;
            });
            receiving_ = false;
            if (probe_ == Probe::armed)
                probe_ = signalled && wake_ && inbound_.empty() ? Probe::woken : Probe::failed;
        }
        wake_ = false;
        if (!up_) throw std::runtime_error("pool connection lost");
        if (fail_receives_ > 0) {
            --fail_receives_;
            throw std::runtime_error("connection lost");
        }
        if (inbound_.empty()) return std::nullopt;
        auto next = std::move(inbound_.front());
        inbound_.pop_front();
        return next;
    }
    void wake_receive() noexcept override {
        std::lock_guard<std::mutex> lock(mu_);
        wake_ = true;
        cv_.notify_all();
    }
    bool arm_receive_probe() {
        std::unique_lock<std::mutex> lock(mu_);
        if (!cv_.wait_for(lock, std::chrono::seconds(5), [&] { return receiving_ && !wake_; }))
            return false;
        probe_ = Probe::armed;
        return true;
    }
    bool receive_woken() {
        std::lock_guard<std::mutex> lock(mu_);
        return probe_ == Probe::woken;
    }
    void push(std::string line) {
        std::lock_guard<std::mutex> lock(mu_);
        inbound_.push_back(std::move(line));
        cv_.notify_all();
    }
    void fail_once() {
        std::lock_guard<std::mutex> lock(mu_);
        fail_receives_ = 1;
        cv_.notify_all();
    }
    void hold_idle(bool hold) {
        std::lock_guard<std::mutex> lock(mu_);
        hold_idle_ = hold;
        cv_.notify_all();
    }
    bool wait_for_held_receive() {
        std::unique_lock<std::mutex> lock(mu_);
        return cv_.wait_for(lock, std::chrono::seconds(5), [&] { return held_; });
    }
    bool interleaved() {
        std::lock_guard<std::mutex> lock(mu_);
        // One ACK and 32 of 64 difficulty frames fit the 33-frame budget.
        return remaining_at_second_ == 32;
    }
    void acknowledge_submits(SubmitBurst burst) {
        std::lock_guard<std::mutex> lock(mu_);
        next_ack_ = 2;
        traffic_ = burst == SubmitBurst::traffic;
        if (burst == SubmitBurst::replace) replacement_ = notify("replacement", miss_target());
    }
    void fail_submit_once() {
        std::lock_guard<std::mutex> lock(mu_);
        fail_submit_ = true;
    }
    int count_method(const char* method) {
        std::lock_guard<std::mutex> lock(mu_);
        int count = 0;
        const auto needle = std::string("\"method\":\"") + method + "\"";
        for (const auto& line : sent_)
            if (line.find(needle) != std::string::npos) ++count;
        return count;
    }
    bool authorize_has(const std::string& fragment) {
        std::lock_guard<std::mutex> lock(mu_);
        for (const auto& line : sent_)
            if (line.find("\"method\":\"mining.authorize\"") != std::string::npos &&
                line.find(fragment) != std::string::npos)
                return true;
        return false;
    }
    bool submit_has(const std::string& fragment) {
        std::lock_guard<std::mutex> lock(mu_);
        for (const auto& line : sent_)
            if (line.find("\"method\":\"mining.submit\"") != std::string::npos &&
                line.find(fragment) != std::string::npos)
                return true;
        return false;
    }
    int submit_proof_length() {
        std::lock_guard<std::mutex> lock(mu_);
        const std::string marker = "\"plain_proof\":\"";
        for (const auto& line : sent_) {
            if (line.find("\"method\":\"mining.submit\"") == std::string::npos) continue;
            const auto at = line.find(marker);
            if (at == std::string::npos) return -1;
            const auto begin = at + marker.size();
            const auto end = line.find('"', begin);
            if (end == std::string::npos) return -1;
            return static_cast<int>(end - begin);
        }
        return -1;
    }

private:
    enum class Probe { off, armed, woken, failed };
    Probe probe_ = Probe::off;
    bool receiving_ = false;
    bool wake_ = false;
    std::mutex mu_;
    std::condition_variable cv_;
    std::deque<std::string> inbound_;
    std::vector<std::string> sent_;
    bool up_ = false;
    int fail_receives_ = 0;
    bool hold_idle_ = false;
    bool held_ = false;
    bool traffic_ = false;
    std::size_t remaining_at_second_ = 0;
    int next_ack_ = 0;
    std::string replacement_;
    bool fail_submit_ = false;
};

struct Gate {
    void release(int count) {
        std::lock_guard<std::mutex> lock(mu);
        budget += count;
        cv.notify_all();
    }
    void pass() {
        std::unique_lock<std::mutex> lock(mu);
        cv.wait(lock, [&] { return budget > 0 || !open; });
        if (budget > 0) --budget;
    }
    void mark() {
        std::lock_guard<std::mutex> lock(mu);
        ++finished;
        cv.notify_all();
    }
    bool wait_finished(int count, int ms) {
        std::unique_lock<std::mutex> lock(mu);
        return cv.wait_for(lock, std::chrono::milliseconds(ms), [&] { return finished >= count; });
    }
    void release_all() {
        std::lock_guard<std::mutex> lock(mu);
        open = false;
        cv.notify_all();
    }
    std::mutex mu;
    std::condition_variable cv;
    int budget = 0;
    int finished = 0;
    bool open = true;
};

EngineOptions options() {
    EngineOptions value;
    value.shape = {128, 128};
    value.pool_host = "example.kryptex.network";
    value.wallet = "testwallet";
    value.worker = "rig";
    value.password = "x";
    value.recv_timeout_ms = 20;
    value.authorize_timeout_ms = 2000;
    value.reconnect_min_ms = 20;
    value.reconnect_max_ms = 80;
    value.defer_a_noise = false;
    return value;
}

neuro::fullk::Result miss_result(const neuro::fullk::Input&) {
    neuro::fullk::Result result;
    result.jackpot_evaluated = true;
    result.jackpot_hit = false;
    return result;
}

struct StopJoin {
    std::atomic<bool>& stop;
    std::thread& worker;
    Gate* gate = nullptr;
    ~StopJoin() {
        stop.store(true);
        if (gate) gate->release_all();
        if (worker.joinable()) worker.join();
    }
};

template<class F>
bool wait_until(F&& ready, int ms) {
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(ms);
    while (std::chrono::steady_clock::now() < deadline) {
        if (ready()) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
    return ready();
}

int report_field(const std::string& report, const std::string& job, const char* key) {
    const auto marker = "\"job_id\":\"" + job + "\"";
    const auto at = report.find(marker);
    if (at == std::string::npos) return -1;
    const auto end = report.find('}', at);
    const auto field = std::string("\"") + key + "\":";
    const auto pos = report.find(field, at);
    if (pos == std::string::npos || pos > end) return -1;
    return std::stoi(report.substr(pos + field.size()));
}

void series_and_overhead(const fs::path& path, double& seconds, std::uint64_t& attempts) {
    ScriptPool pool;
    const auto job = notify("job-a", miss_target());
    pool.push(job);
    Coordinator coordinator;
    MinerLedger ledger(path, "series");
    auto opt = options();
    opt.max_attempts = 70;
    std::atomic<bool> stop{false};
    EngineStats stats;
    const auto started = std::chrono::steady_clock::now();
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stats.attempts.load() >= 8; }, 20000), "series attempts did not start");
    pool.push(job);
    require(wait_until([&] { return stats.duplicates.load() >= 1; }, 5000), "duplicate notify did not keep the ticket");
    require(wait_until([&] { return stats.attempts.load() >= 70; }, 60000), "series did not reach 70 attempts");
    stop.store(true);
    join.worker.join();
    seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
    attempts = stats.attempts.load();
    require(attempts == 70, "series attempt count");
    require(stats.misses.load() == 70, "series misses");
    require(stats.submits.load() == 0, "misses must not be submitted");
    require(pool.authorize_has("\"wallet\":\"testwallet.rig\""), "kryptex wallet append");
    require(pool.authorize_has("\"type\":\"v2\""), "authorize requests gzip");
    const auto report = ledger.report_json();
    require(report_field(report, "job-a", "next") == 6, "second series continues at index 6");
    require(ledger.bytes() < 4ull * 1024ull * 1024ull && ledger.frames() <= 32768, "series ledger bound");
}

void job_change_and_return(const fs::path& path) {
    ScriptPool pool;
    pool.push(notify("job-a", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "jobs");
    auto opt = options();
    opt.pool_host = "pool.example";
    std::atomic<bool> stop{false};
    EngineStats stats;
    Gate gate;
    const auto compute = [&](const neuro::fullk::Input&) {
        gate.pass();
        auto result = miss_result({});
        gate.mark();
        return result;
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker, &gate};
    require(wait_until([&] { return pool.count_method("mining.authorize") >= 1; }, 5000), "job authorize");
    gate.release(4);
    require(gate.wait_finished(4, 15000), "prefix on the first job");
    pool.push(notify("job-a", miss_target()));
    require(wait_until([&] { return stats.duplicates.load() >= 1; }, 5000), "duplicate while the first job is current");
    pool.push(notify("job-b", miss_target()));
    require(wait_until([&] {
        std::lock_guard<std::mutex> lock(stats.text_mu);
        return stats.job_id == "job-b";
    }, 5000), "job change");
    gate.release(3);
    require(gate.wait_finished(7, 15000), "work after the job change");
    pool.push(notify("job-a", miss_target()));
    require(wait_until([&] {
        std::lock_guard<std::mutex> lock(stats.text_mu);
        return stats.job_id == "job-a";
    }, 5000), "return to the first job");
    gate.release(2);
    require(gate.wait_finished(9, 15000), "work after the job returned");
    stop.store(true);
    gate.release_all();
    join.worker.join();
    const auto report = ledger.report_json();
    require(report_field(report, "job-a", "next") >= 4, "returned job keeps the spent prefix");
    require(report_field(report, "job-b", "next") >= 1, "changed job starts its own series");
    require(stats.attempts == stats.misses.load() && stats.tiles == stats.misses * neuro::fullk::tile_count(opt.shape)
            && stats.stale == 0,
            "cancelled work must not increase displayed throughput");
    require(pool.count_method("mining.submit") == 0, "job changes do not submit misses");
    require(!pool.authorize_has("\"wallet\":\"testwallet.rig\""), "non-kryptex host does not append the worker");
}

void drop_before_submit(const fs::path& path) {
    ScriptPool pool;
    pool.push(notify("job-a", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "drop");
    auto opt = options();
    opt.pool_host = "pool.example";
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stats.attempts.load() >= 3; }, 15000), "drop setup");
    pool.fail_once();
    require(wait_until([&] { return pool.count_method("mining.authorize") >= 2; }, 5000), "reconnect reauthorizes");
    {
        std::lock_guard<std::mutex> lock(stats.text_mu);
        require(stats.job_id.empty(), "disconnected job must not remain current");
    }
    pool.push(notify("job-b", miss_target()));
    require(wait_until([&] {
        std::lock_guard<std::mutex> lock(stats.text_mu);
        return stats.job_id == "job-b" && stats.last_error.empty() && stats.retry_ms == 0;
    }, 5000), "fresh work clears the last transport error");
    stop.store(true);
    join.worker.join();
    require(pool.count_method("mining.submit") == 0, "a drop before a share sends nothing");
    require(stats.connections.load() >= 2, "drop opens a new connection");
    require(stats.submits.load() == 0, "drop submit counter");
}

void restart_continues(const fs::path& path) {
    {
        ScriptPool pool;
        pool.push(notify("job-a", miss_target()));
        Coordinator coordinator;
        MinerLedger ledger(path, "restart");
        auto opt = options();
        opt.pool_host = "pool.example";
        opt.max_attempts = 8;
        std::atomic<bool> stop{false};
        EngineStats stats;
        std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
        StopJoin join{stop, worker};
        require(wait_until([&] { return stats.attempts.load() >= 8; }, 20000), "restart prefix");
        stop.store(true);
        join.worker.join();
    }
    {
        MinerLedger again(path, "restart");
        require(report_field(again.report_json(), "job-a", "next") == 8, "reopen continues at the next index");
    }
    {
        ScriptPool pool;
        pool.push(notify("job-a", miss_target()));
        Coordinator coordinator;
        MinerLedger ledger(path, "restart");
        auto opt = options();
        opt.pool_host = "pool.example";
        opt.max_attempts = 4;
        std::atomic<bool> stop{false};
        EngineStats stats;
        std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
        StopJoin join{stop, worker};
        require(wait_until([&] { return stats.attempts.load() >= 4; }, 20000), "restart continuation");
        stop.store(true);
        join.worker.join();
        require(stats.submits.load() == 0, "restart does not resend misses");
    }
    {
        MinerLedger final(path, "restart");
        require(report_field(final.report_json(), "job-a", "next") == 12, "second process advanced the same series");
    }
}

void lost_ack_is_not_resent(const fs::path& path) {
    const auto job = notify("proof-job", easy_target());
    {
        ScriptPool pool;
        pool.push(job);
        Coordinator coordinator;
        MinerLedger ledger(path, "proof");
        auto opt = options();
        opt.pool_host = "pool.example";
        opt.max_attempts = 1;
        std::atomic<bool> stop{false};
        EngineStats stats;
        std::thread worker([&] {
            run_miner(coordinator, ledger, pool, neuro::fullk::reference, opt, stop, stats);
        });
        StopJoin join{stop, worker};
        require(wait_until([&] { return stats.submits.load() >= 1; }, 120000), "real proof was not submitted");
        pool.fail_once();
        require(wait_until([&] { return stats.unknown.load() >= 1 && pool.count_method("mining.authorize") >= 2; }, 5000),
                "lost response did not drop the connection");
        require(pool.count_method("mining.submit") == 1, "lost response was not resent in-process");
        require(pool.submit_has("\"hs\":0"), "submit hashrate stays zero");
        const int zipped = pool.submit_proof_length();
        require(zipped > 1000 && zipped < 30000, "v2 submit must carry one gzip proof, not the raw proof");
        stop.store(true);
        join.worker.join();
    }
    {
        MinerLedger reopened(path, "proof");
        const auto report = reopened.report_json();
        require(report_field(report, "proof-job", "uncertain") == 1, "lost ack stays uncertain");
        require(report_field(report, "proof-job", "next") == 1, "the found index stays spent");
    }
    {
        ScriptPool pool;
        pool.push(job);
        Coordinator coordinator;
        MinerLedger ledger(path, "proof");
        auto opt = options();
        opt.pool_host = "pool.example";
        opt.max_attempts = 3;
        std::atomic<bool> stop{false};
        EngineStats stats;
        std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
        StopJoin join{stop, worker};
        require(wait_until([&] { return stats.attempts.load() >= 3; }, 20000), "work after the lost ack");
        stop.store(true);
        join.worker.join();
        require(pool.count_method("mining.submit") == 0, "restart does not resend the uncertain share");
        require(stats.accepted.load() == 0, "a synthetic gap is not an acceptance");
    }
    {
        MinerLedger after(path, "proof");
        require(report_field(after.report_json(), "proof-job", "uncertain") == 1, "uncertain share remains after more work");
    }
}

void delayed_share_at_rollover(const fs::path& path) {
    ScriptPool pool;
    pool.push(notify("boundary", easy_target()));
    pool.hold_idle(true);
    Coordinator coordinator;
    MinerLedger ledger(path, "boundary");
    auto opt = options();
    opt.max_attempts = 65;
    std::atomic<bool> stop{false};
    EngineStats stats;
    int index = 0;
    const auto compute = [&](const neuro::fullk::Input& input) {
        // Only the final attempt of the first series produces a real proof.
        if (index++ == 63) return neuro::fullk::reference(input);
        return miss_result(input);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker};
    const bool ready = wait_until([&] { return stats.attempts >= 64; }, 15000);
    const bool premature = wait_until([&] { return stats.attempts > 64; }, 80);
    pool.hold_idle(false);
    require(ready && !premature, "the current seed must survive until the pending find is committed");
    require(wait_until([&] { return stats.submits == 1 && stats.attempts == 65; }, 5000),
            "one submit and the next series must proceed before the ACK");
    pool.push("{\"id\":2,\"result\":true}");
    pool.push("{\"id\":2,\"result\":true}");
    require(wait_until([&] { return stats.accepted == 1 && stats.unmatched_responses == 1; }, 5000),
            "duplicate ACK must not count as another share");
    stop.store(true);
    worker.join();
    require(stats.found == 1 && stats.misses == 64 && !stats.unknown && !stats.stale && !stats.fatal,
            "series rollover lost a find or miscounted a response");
    require(stats.tiles == 64 * neuro::fullk::tile_count(opt.shape) + 1,
            "scalar hit counts only the tiles actually inspected");
}

void first_job_timeout(const fs::path& path) {
    ScriptPool pool;
    pool.push("{\"id\":null,\"method\":\"mining.set_difficulty\",\"params\":[1000000]}");
    Coordinator coordinator;
    MinerLedger ledger(path, "first-job");
    auto opt = options();
    opt.first_job_timeout_ms = 80;
    opt.recv_timeout_ms = 1000;
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return pool.count_method("mining.authorize") >= 2; }, 3000),
            "authorized but silent pool must trigger another connection");
    {
        std::lock_guard<std::mutex> lock(stats.text_mu);
        require(stats.last_error == "first job timed out", "silent session must expire");
    }
    pool.push("{\"id\":null,\"method\":\"mining.notify\",\"params\":{\"job_id\":\"new\",\"header\":\"" +
              header_hex() + "\",\"cert_version\":3}}");
    require(wait_until([&] {
        std::lock_guard<std::mutex> lock(stats.text_mu);
        return stats.last_error == "missing target requires confirmed difficulty";
    }, 3000), "difficulty must not cross connections");
    stop.store(true);
    worker.join();
    require(!stats.attempts && !stats.unknown && !stats.fatal && !stats.jobs,
            "first job timeout must be retryable without consuming work");
}

// Exercise the device result contract with the CPU oracle, without CUDA.
neuro::fullk::Result deferred_hit(const neuro::fullk::Input& input) {
    neuro::pearl::PreparedInput prepared;
    prepared.noisy.shape = input.shape;
    prepared.noisy.bt_resident_stamp = input.bt_resident_stamp;
    prepared.signal_stamp = input.signal_stamp;
    prepared.signal_attempt = input.signal_attempt;
    prepared.a_noise_seed = input.a_noise_seed;
    neuro::pearl::fuse_noisy_a(prepared);
    auto result = neuro::fullk::reference(prepared.noisy);
    result.jackpot_evaluated = true;
    result.jackpot_hit = true;
    result.jackpot_row = result.jackpot_col = 0;
    return result;
}

void publish_permit(const fs::path& path, int seq, int rate, bool drop = false) {
    using namespace std::chrono;
    auto tmp = path;
    tmp += ".next";
    const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
    out << "NIF1 " << ms << ' ' << seq << ' ' << rate << ' ' << drop << '\n';
    out.close();
    if (!out) throw std::runtime_error("controlled permit write failed");
    fs::rename(tmp, path);
}

enum class DrainResult { success, exception, invalid_buffers, replaced };

void drain_events(const fs::path& path, DrainResult result, bool hit = false, int fail_flush = 0) {
    using namespace std::chrono;
    const auto now_ns = [] { return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count(); };
    // Count complete, flushed records while running. Parse the bytes only after join.
    EngineStats stats;
    struct Records : std::stringbuf {
        Records(EngineStats& stats, int fail) : observed(stats), fail_at(fail) {}
        EngineStats& observed;
        const int fail_at;
        std::uint64_t tiles_at_hold = 0;
        std::atomic<int> count{0};
        int sync() override {
            const int index = ++count;
            if (index == 3) tiles_at_hold = observed.tiles.load();
            return index == fail_at ? -1 : 0;
        }
    } records(stats, fail_flush);
    std::ostream events(&records);
    const auto signal = fs::path(path.string() + ".signal");
    ScriptPool pool;
    Coordinator coordinator;
    MinerLedger ledger(path, "drain");
    auto opt = options();
    opt.max_attempts = 2;
    InferenceGate gate(signal, stats.inference_duty, nullptr, &events);
    opt.gate = &gate;
    if (hit) {
        opt.defer_a_noise = true;
        pool.acknowledge_submits(SubmitBurst::normal);
    }
    AttemptProfile timing;
    if (!hit) timing.attempts = AttemptProfile::warmup;
    opt.timing = &timing;
    Gate first;
    std::atomic<bool> stop{false};
    int calls = 0;
    std::int64_t entered = 0;
    Compute compute = [&](const neuro::fullk::Input& input) {
        if (++calls == 1) {
            entered = now_ns();
            first.mark();
            first.pass();
            if (result == DrainResult::exception) throw std::runtime_error("controlled callback failed");
            if (result == DrainResult::invalid_buffers) return neuro::fullk::Result{};
            if (hit) return deferred_hit(input);
        }
        return miss_result(input);
    };
    publish_permit(signal, 1, 1000);
    struct ResumeOnExit { ~ResumeOnExit() { resume_compute(); } } resume_on_exit;
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker, &first};
    require(wait_until([&] { return stats.inference_duty == 1000; }, 2000), "idle permit ignored");
    publish_permit(signal, 2, 0);
    require(wait_until([&] { return records.count == 1; }, 2000) && !stats.jobs,
            "no drain acknowledgment while waiting for a job");
    pool.push(notify("drain", hit ? easy_target() : miss_target()));
    publish_permit(signal, 3, 1000);
    require(first.wait_finished(1, 5000), "instrumented callback did not enter");
    if (result == DrainResult::replaced) {
        pool.push(notify("replacement", miss_target()));
        require(wait_until([&] { return stats.jobs == 2; }, 2000), "replacement did not reach the callback");
    }
    publish_permit(signal, 4, 0);
    std::this_thread::sleep_for(milliseconds(20));
    require(records.count == 1 && !stats.attempts, "acknowledged unfinished callback");
    const auto released = now_ns();
    first.release_all();
    if (fail_flush) {
        require(wait_until([&] { return stats.fatal.load(); }, 5000), "event failure not fatal");
        worker.join();
        const auto report = ledger.report_json();
        if (!hit) {
            const bool cancelled = result == DrainResult::replaced;
            const unsigned completed = cancelled ? 0 : 1;
            require(calls == 1 && stop && stats.errors == 1 && records.count == 2 &&
                        records.str().find("\nNRESUME1 3 ") != std::string::npos &&
                        stats.last_error.find("resume event write failed") != std::string::npos,
                    "lost resume failure or launched more work");
            require(stats.cancelled == unsigned(cancelled) && stats.misses == completed &&
                        stats.attempts == completed && timing.attempts == AttemptProfile::warmup + completed &&
                        stats.tiles == completed * neuro::fullk::tile_count(opt.shape) && !stats.found &&
                        !stats.submits && !pool.count_method("mining.submit"),
                    "resume failure lost or miscounted a completed callback");
            const int series = report_field(report, "drain", "series");
            require(ledger.healthy() && series > 0 && report_field(report, "drain", "next") == 1,
                    "resume failure changed the reserved prefix");
            // A running slot also advances next. Only a settled slot rejects another finish.
            bool closed = false;
            try { ledger.finish(series, 0, AttemptOutcome::miss); }
            catch (const std::runtime_error&) { closed = true; }
            require(closed, "resume failure left the attempt running");
            return;
        }
        require(calls == 1 && records.count == fail_flush && stats.errors == 1 &&
                    stats.tiles == neuro::fullk::tile_count(opt.shape) && stats.attempts == 1 &&
                    stats.found == 1 && stats.submits == 1 && stats.accepted == 1 &&
                    !stats.unknown && !stats.stale && ledger.healthy() &&
                    report_field(report, "drain", "next") == 1 &&
                    pool.count_method("mining.submit") == 1, "event failure lost or replayed a verified hit");
        return;
    } else if (result != DrainResult::success) {
        require(wait_until([&] { return stats.fatal.load(); }, 2000), "failed callback not fatal");
    } else {
        require(wait_until([&] { return stats.inference_duty == 0 && stats.attempts == 1; }, 2000)
                    && records.count == 3, "did not drain the first callback");
        if (hit) require(wait_until([&] { return stats.accepted == 1; }, 5000), "missing timed hit");
        suspend_compute(false);
        publish_permit(signal, 5, 0);
        require(wait_until([&] { return records.count == 4; }, 2000),
                "new hold ignored on a drained, manually paused worker");
        publish_permit(signal, 6, 1000);
        require(wait_until([&] { return stats.inference_duty == 1000; }, 2000) && records.count == 4 &&
                    stats.attempts == 1, "acknowledged resume before work");
        resume_compute();
        require(wait_until([&] { return stats.attempts == 2; }, 2000), "no work on resume");
    }
    stop.store(true);
    worker.join();
    std::ostringstream report;
    timing.write(report);
    if (hit) {
        require(timing.attempts == 2 && timing.hits.size() == 1 && stats.found == 1 &&
                stats.submits == 1 && stats.misses == 1, "warmup hit changed accounting");
        require(records.tiles_at_hold == neuro::fullk::tile_count(opt.shape) &&
                    stats.tiles == 2 * records.tiles_at_hold, "completed work counted late or twice");
    } else if (result == DrainResult::success) {
        require(timing.attempts == AttemptProfile::warmup + 2 && timing.groups[5].count == 1
                && timing.groups[5].gaps == 1 && timing.groups[0].count == 1
                && timing.groups[0].gaps == 0, "wrong sample or gap count");
        require(timing.groups[5].ns[AttemptProfile::submitted] >= 10000000 &&
                report.str().find("NSTEP2 5 1 ") != std::string::npos, "lost blocked callback timing");
        for (const auto& group : timing.groups)
            for (const auto ns : group.ns) require(ns >= 0, "negative controlled stage duration");
    } else {
        require(timing.attempts == AttemptProfile::warmup && report.str().empty(),
                "invalid result credited as a timed completion");
    }
    std::istringstream trace(records.str());
    std::string tag;
    std::int64_t seq, seen, admit, submit, done, ack, resume, first_admit, previous;
    const auto drain = [&](int expected) {
        require((trace >> tag >> seq >> seen >> admit >> submit >> done >> ack) &&
                    tag == "NDRAIN1" && seq == expected && seen > 0 && ack >= seen,
                "missing or malformed NDRAIN1");
    };
    drain(2);
    require(!admit && !submit && !done, "idle drain claimed prior work");
    if (result != DrainResult::success) {
        require(records.count == 1 && !(trace >> tag) && !stats.attempts && calls == 1,
                "failed callback yielded successful drain or resume");
        return;
    }
    require((trace >> tag >> seq >> resume >> first_admit >> previous) && tag == "NRESUME1" &&
                seq == 3 && first_admit >= ack && !previous, "missing or invalid first completion");
    drain(4);
    require(admit == first_admit && admit <= submit && submit <= entered && entered <= released &&
                released <= done && done == resume && done <= seen,
            "drain timestamps do not bound the synchronous callback");
    if (hit) {
        std::istringstream rows(report.str());
        std::int64_t completed, before, built, checked, writing, written, finished;
        require((rows >> tag >> completed >> before >> built >> checked >> writing >> written >> finished)
                    && tag == "NHIT1" && completed == done && completed <= before && before <= built
                    && built <= checked && checked <= seen && ack <= writing && writing <= written
                    && written <= finished && !(rows >> tag), "hit hold was not serviced before ledger I/O");
    }
    const auto first_ack = ack;
    drain(5);
    require(done == resume && seen >= first_ack, "new idle drain reused an older acknowledgment");
    require((trace >> tag >> seq >> resume >> first_admit >> previous) && tag == "NRESUME1" &&
                seq == 6 && previous == done && first_admit >= ack && resume >= first_admit &&
                !(trace >> tag) && !stats.fatal && calls == 2, "wrong or duplicated resume");
}

void drain_full_queue(const fs::path& path) {
    ScriptPool pool;
    pool.push(notify("full", easy_target()));
    pool.hold_idle(true);
    pool.acknowledge_submits(SubmitBurst::normal);
    Coordinator coordinator;
    MinerLedger ledger(path, "full");
    const auto signal = fs::path(path.string() + ".signal");
    EngineStats stats;
    std::ostringstream events;
    InferenceGate gate(signal, stats.inference_duty, nullptr, &events);
    auto opt = options();
    opt.gate = &gate;
    opt.defer_a_noise = true;
    opt.result_queue_cap = 1;
    opt.max_attempts = 2;
    std::atomic<bool> stop{false};
    publish_permit(signal, 1, 1000);
    const auto compute = [&](const neuro::fullk::Input& input) {
        if (!pool.wait_for_held_receive()) throw std::runtime_error("receiver not held");
        return deferred_hit(input);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker};
    const bool full = wait_until([&] { return stats.found == 2 && stats.attempts == 1; }, 3000);
    publish_permit(signal, 2, 0);
    const bool drained = wait_until([&] { return stats.inference_duty == 0; }, 1000)
                      && stats.attempts == 1 && stats.submits == 0;
    pool.hold_idle(false);
    const bool accepted = wait_until([&] { return stats.accepted == 2; }, 3000);
    stop.store(true);
    worker.join();
    require(full && drained && events.str().find("NDRAIN1 2 ") != std::string::npos,
            "queue pressure prevented a hold before transport release");
    require(accepted && !stats.fatal && stats.found == 2 && stats.attempts == 2 &&
                stats.tiles == 2 * neuro::fullk::tile_count(opt.shape) && stats.submits == 2 &&
                pool.count_method("mining.submit") == 2 && !stats.stale && !stats.unknown &&
                report_field(ledger.report_json(), "full", "next") == 2,
            "hold during a full queue lost or duplicated a verified hit");
}

enum class PauseEvent { cold, missing, expired };

void manual_pause_control(const fs::path& path, PauseEvent event, bool release) {
    ScriptPool pool;
    pool.push(notify("paused", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "paused");
    EngineStats stats;
    auto opt = options();
    opt.max_attempts = 2;
    const auto signal = fs::path(path.string() + ".signal");
    static std::atomic<int> reclaims{0};
    reclaims = 0;
    InferenceGate gate(signal, stats.inference_duty, release ? +[] { ++reclaims; } : nullptr);
    opt.gate = &gate;
    Gate first;
    std::atomic<int> launches{0};
    std::atomic<bool> stop{false}, paused{false};
    Compute one = [&](const neuro::fullk::Input& input) {
        if (++launches == 1) {
            first.mark();
            first.pass();
        }
        return miss_result(input);
    };
    publish_permit(signal, 1, 1000);
    struct ResumeOnExit { ~ResumeOnExit() { resume_compute(); } } resume_on_exit;
    std::thread worker([&] { run_miner(coordinator, ledger, pool, one, opt, stop, stats); });
    StopJoin join{stop, worker, &first};
    require(first.wait_finished(1, 5000), "first controlled callback did not enter");

    // Press P with a lease in flight. Its acknowledgment must wait for the callback.
    std::thread pause([&] { suspend_compute(false); paused.store(true); });
    const bool waiting = wait_until(compute_suspended, 2000) && !paused.load();
    first.release_all();
    pause.join();
    require(waiting && paused && wait_until([&] { return stats.attempts == 1; }, 2000),
            "manual pause failed to drain the in-flight callback");
    require(stats.inference_duty == 1000 && reclaims == 0, "unexpected reclaim on P");

    if (event == PauseEvent::cold) publish_permit(signal, 2, 0, true);
    if (event == PauseEvent::missing) require(fs::remove(signal), "remove controlled permit");
    // On expiry the file stays untouched, including its original sequence number.
    const int expected = event == PauseEvent::cold ? 0 : -1;
    require(wait_until([&] { return stats.inference_duty == expected; }, 2000),
            "stale inference duty during manual pause");
    const int drops = release ? 1 : 0;
    require(reclaims == drops && launches == 1 && stats.attempts == 1 && compute_suspended(),
            "incorrect reclaim or extra launch while paused");
    // Make cold, lost and then cold observable even when the expected initial duty was zero.
    if (event == PauseEvent::cold) {
        require(fs::remove(signal) && wait_until([&] { return stats.inference_duty == -1; }, 2000),
                "signal loss after a cold hold was ignored");
    }
    publish_permit(signal, 3, 0, true);
    require(wait_until([&] { return stats.inference_duty == 0; }, 2000),
            "cold frame ignored during manual pause");
    publish_permit(signal, 4, 1000);
    require(wait_until([&] { return stats.inference_duty == 1000; }, 2000) &&
                compute_suspended() && launches == 1 && reclaims == drops,
            "a fresh permit bypassed P or repeated reclaim");
    resume_compute();
    require(wait_until([&] { return stats.attempts == 2; }, 2000),
            "engine failed to resume after manual pause");
    stop.store(true);
    worker.join();
    require(!stats.fatal && !stats.cancelled && stats.jobs == 1 && stats.misses == 2 &&
                launches == 2 && reclaims == drops && report_field(ledger.report_json(), "paused", "next") == 2,
            "manual resume changed the job or attempt prefix");
}

void controlled_compact(const fs::path& path) {
    // One callback per attempt with only the current seed reserved on
    // disk. Revoke the grant from inside the first callback.
    const auto notification = notify("controlled", miss_target());
    const auto before = fs::path(path.string() + ".during");
    const auto signal = fs::path(path.string() + ".signal");
    ScriptPool pool;
    pool.push(notification);
    Coordinator coordinator;
    MinerLedger ledger(path, "controlled");
    EngineStats stats;
    auto opt = options();
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = 2;
    InferenceGate gate(signal, stats.inference_duty);
    opt.gate = &gate;
    std::atomic<bool> stop{false};
    int calls = 0;
    Compute one = [&](const neuro::fullk::Input& input) {
        if (input.signal_attempt != static_cast<unsigned>(calls) ||
            input.signal_rows.size() != static_cast<unsigned>(calls + 1) ||
            report_field(ledger.report_json(), "controlled", "next") != calls + 1)
            throw std::runtime_error("controlled compact not a single reserved panel");
        if (++calls == 1) {
            fs::copy_file(path, before);
            publish_permit(signal, 2, 0);
            std::this_thread::sleep_for(std::chrono::milliseconds(8));
        }
        return miss_result(input);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, one, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stats.jobs > 0; }, 5000), "controlled missing job");
    require(stats.attempts == 0, "work before initial grant");
    publish_permit(signal, 1, 1000);
    require(wait_until([&] { return stats.inference_duty == 0 || stats.fatal; }, 4000) &&
                !stats.fatal && stats.attempts == 1 && stats.misses == 1, "failed to honor compact hold");
    publish_permit(signal, 3, 1000);
    require(wait_until([&] { return stats.attempts == 2 || stats.fatal; }, 4000), "compact did not resume");
    stop.store(true);
    worker.join();
    require(!stats.fatal && calls == 2 && stats.misses == 2 && !stats.cancelled &&
                stats.tiles == 2 * neuro::fullk::tile_count(opt.shape), "incorrect compact work accounting");
    auto job = parse_message(notification).job;
    job.shape = opt.shape;
    const auto stopped = fs::path(path.string() + ".stopped");
    fs::copy_file(path, stopped);
    const auto crash = MinerLedger(before, "controlled").claim(job);
    const auto clean = MinerLedger(stopped, "controlled").claim(job);
    require(crash.series == 2 && crash.index == 0 && clean.series == 1 && clean.index == 2,
            "controlled compact lost the disk window or the exact clean prefix");
}

void batch_guards(const fs::path& path) {
    ScriptPool pool;
    Coordinator coordinator;
    MinerLedger ledger(path, "batch-guards");
    EngineStats stats;
    InferenceGate gate(path, stats.inference_duty);
    std::atomic<bool> stop{true};
    for (int reason = 0; reason < 3; ++reason) {
        auto opt = options();
        opt.defer_a_noise = reason != 0;
        opt.reserve_group = reason != 1;
        if (reason == 2) opt.gate = &gate;
        opt.scan_batch = [](std::uint32_t, const NextPanel&, const std::function<void()>&) {
            return std::vector<int>{};
        };
        bool rejected = false;
        try { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); }
        catch (const std::invalid_argument&) { rejected = true; }
        require(rejected && !stats.connections, "incompatible batch mode was not refused at startup");
    }
}

void batch_prefix(const fs::path& path, int capacity, const std::vector<std::uint32_t>& after_restart,
                  std::uint32_t width = 0) {
    // Restart from a partial series. Neither a fresh batch nor a restored one
    // may run across index 63 or past max_attempts.
    for (const int limit : {5, 68}) {
        ScriptPool pool;
        pool.push(notify("batch", miss_target()));
        Coordinator coordinator;
        MinerLedger ledger(path, "batch-prefix");
        auto opt = options();
        opt.defer_a_noise = opt.reserve_group = true;
        opt.result_queue_cap = capacity;
        opt.scan_batch_limit = width;
        opt.max_attempts = limit;
        std::atomic<bool> stop{false};
        EngineStats stats;
        std::vector<std::uint32_t> sizes;
        std::uint32_t index = limit == 5 ? 0 : 5;
        opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                             const std::function<void()>& before_wait) {
            if (before_wait) throw std::runtime_error("unexpected noncompact pre-wait callback");
            sizes.push_back(count);
            if (report_field(ledger.report_json(), "batch", "next") != static_cast<int>(index + count))
                throw std::runtime_error("batch started before every slot was reserved");
            for (std::uint32_t i = 0; i < count; ++i) {
                const auto* panel = next();
                if (!panel || panel->signal_attempt != index++ || !panel->device_fuse_a)
                    throw std::runtime_error("batch panel order");
            }
            if (index == neuro::pearl::max_attempts) index = 0;
            return std::vector<int>(count, -1);
        };
        std::size_t observed = 0;
        opt.scan_batch_issued = [&](std::uint32_t requested, std::uint32_t delivered) {
            if (observed >= sizes.size() || requested != sizes[observed] ||
                delivered != sizes[observed])
                throw std::runtime_error("dispatch accounting differs from scanner panels");
            ++observed;
        };
        std::atomic<bool> returned{false};
        std::thread worker([&] {
            run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats);
            returned.store(true);
        });
        StopJoin join{stop, worker};
        require(wait_until([&] { return stats.attempts == static_cast<unsigned>(limit) || stop.load(); },
                           15000), "batch progress stalled");
        if (limit == 5)
            require(wait_until([&] { return returned.load(); }, 5000),
                    "attempt cap must terminate without an external console");
        stop.store(true);
        worker.join();
        require(!stats.batch_report_failed && observed == sizes.size(),
                "batch dispatch was not reported once per call");
        std::vector<std::uint32_t> first_sizes;
        for (std::uint32_t left = 5; left > 0;) {
            const std::uint32_t take = width > 0 && width < left ? width : left;
            first_sizes.push_back(take);
            left -= take;
        }
        const auto expected = limit == 5 ? first_sizes : after_restart;
        require(!stats.fatal && sizes == expected && !stats.cancelled && !stats.submits &&
                    stats.misses == static_cast<unsigned>(limit) &&
                    stats.tiles == stats.misses * neuro::fullk::tile_count(opt.shape),
                "batch lost progress, exceeded its limit or crossed the series boundary");
        require(report_field(ledger.report_json(), "batch", "next") == (limit == 5 ? 5 : 9),
                "clean shutdown must persist the actual reserved prefix");
    }
}

enum class DispatchCase { empty, cancel, invalid, scanner_fault, observer_fault };

void batch_dispatch(const fs::path& path, DispatchCase scenario) {
    ScriptPool pool;
    pool.push(notify("dispatch", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "dispatch");
    auto opt = options();
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = 48;
    opt.scan_batch_limit = 16;
    opt.max_attempts = 16;
    std::atomic<bool> stop{false};
    EngineStats stats;
    int reports = 0;
    std::uint32_t requested = 0, delivered = 99;
    const bool fail_observer = scenario == DispatchCase::observer_fault ||
                               scenario == DispatchCase::scanner_fault;
    opt.scan_batch_issued = [&](std::uint32_t asked, std::uint32_t got) {
        requested = asked;
        delivered = got;
        ++reports;
        if (fail_observer) throw std::runtime_error("observer fault");
    };
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>&) {
        if (count != 16) throw std::runtime_error("unexpected requested width");
        if (scenario == DispatchCase::observer_fault) {
            for (std::uint32_t i = 0; i < count; ++i)
                if (!next()) throw std::runtime_error("missing panel");
            return std::vector<int>(count, -1);
        }
        const bool empty = scenario == DispatchCase::empty;
        if (!empty && !next()) throw std::runtime_error("missing initial panel");
        if (scenario == DispatchCase::scanner_fault) throw std::runtime_error("scan fault");
        stop.store(true);
        if (next()) throw std::runtime_error("cancelled batch still issued a panel");
        // Only the negative control fabricates results for unissued panels.
        if (scenario == DispatchCase::invalid) return std::vector<int>(count, -1);
        return std::vector<int>(empty ? 0 : 1, -1);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stop.load() || stats.attempts == 16; }, 15000),
            "batch did not stop or complete");
    worker.join();
    const unsigned expected = scenario == DispatchCase::empty ? 0 :
                              scenario == DispatchCase::observer_fault ? 16 : 1;
    require(reports == 1 && requested == 16 && delivered == expected &&
                stats.batch_report_failed == fail_observer,
            "wrong transfer count or observer state");
    require(report_field(ledger.report_json(), "dispatch", "next") == 16 && !stats.submits,
            "dispatch reporting changed the reserved prefix");
    if (scenario == DispatchCase::invalid || scenario == DispatchCase::scanner_fault) {
        const auto error = scenario == DispatchCase::invalid ? "incomplete batch result" : "scan fault";
        require(stats.fatal && stats.errors == 1 && !stats.attempts && !stats.tiles &&
                    stats.last_error.find(error) != std::string::npos,
                "observer masked a scanner error or counted failed work");
    } else {
        require(!stats.fatal && !stats.errors && stats.attempts <= expected &&
                    stats.attempts + stats.cancelled == 16 && stats.misses == stats.attempts &&
                    stats.tiles == stats.misses * neuro::fullk::tile_count(opt.shape),
                "cancelled batch inflated throughput or lost work");
        if (scenario == DispatchCase::observer_fault)
            require(stats.attempts == 16, "observer interrupted a successful batch");
    }
}

void batch_before_wait(const fs::path& path, int limit) {
    const auto notification = notify("window", miss_target());
    const auto before = fs::path(path.string() + ".before");
    const auto after = fs::path(path.string() + ".after");
    ScriptPool pool;
    pool.push(notification);
    Coordinator coordinator;
    MinerLedger ledger(path, "window");
    auto opt = options();
    opt.shape = {1536, 5120};
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = batch_capacity(opt.shape);
    opt.max_attempts = limit;
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::uint32_t panels = 0, calls = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next,
                         const std::function<void()>& before_wait) {
        std::uint64_t stamp = 0;
        for (std::uint32_t i = 0; i < count; ++i) {
            const auto* panel = next();
            if (!panel || panel->signal_attempt != panels % 64 || !panel->signal_stamp)
                throw std::runtime_error("unexpected compact attempt before wait");
            stamp = panel->signal_stamp;
            ++panels;
        }
        const bool more = !limit || panels < static_cast<std::uint32_t>(limit);
        if (bool(before_wait) != (panels % 64 == 0 && more))
            throw std::runtime_error("wrong compact pre-wait callback boundary");
        if (before_wait) {
            // All panels are enqueued, but no miss has been reported yet.
            if (panels == 512) fs::copy_file(path, before);
            before_wait();
            ++calls;
            if (panels == 512) fs::copy_file(path, after);
        }
        if (panels % neuro::pearl::max_attempts == 0) {
            bool stale = false;
            std::vector<std::int8_t> signal;
            try {
                neuro::pearl::copy_cached_signal(stamp, neuro::pearl::max_attempts - 1, signal);
            } catch (const std::invalid_argument&) {
                stale = true;
            }
            if (stale != bool(before_wait))
                throw std::runtime_error("unexpected compact cache reset boundary");
        }
        if (!limit && panels == 64) stop.store(true);
        return std::vector<int>(count, -1);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    const auto expected = static_cast<std::uint32_t>(limit ? limit : 64);
    require(wait_until([&] { return stats.attempts == expected || stop.load(); }, 15000),
            "compact pre-wait scan stalled");
    stop.store(true);
    worker.join();
    require(!stats.fatal && panels == expected && stats.misses == expected &&
                stats.attempts == expected && !stats.cancelled && !stats.submits &&
                calls == (limit ? (expected - 1) / 64 : 1),
            "pre-wait hook skipped a boundary or consumed extra attempts");
    if (limit != 513) return;

    auto job = parse_message(notification).job;
    job.shape = opt.shape;
    const auto stopped = fs::path(path.string() + ".stopped");
    fs::copy_file(path, stopped);
    const auto crash_before = MinerLedger(before, "window").claim(job);
    const auto crash_after = MinerLedger(after, "window").claim(job);
    const auto clean = MinerLedger(stopped, "window").claim(job);
    require(crash_before.series == 9 && crash_before.index == 0 &&
                crash_after.series == 16 && crash_after.index == 0 &&
                clean.series == 9 && clean.index == 1 && clean.seed == crash_before.seed,
            "pre-wait renewal failed to separate crash coverage from the live prefix");
}

void batch_hits(const fs::path& path, bool fail_last, SubmitBurst burst = SubmitBurst::normal) {
    const bool replace_after_ack = burst == SubmitBurst::replace;
    ScriptPool pool;
    pool.push(notify("all-hits", easy_target()));
    pool.hold_idle(true);
    pool.acknowledge_submits(burst);
    Coordinator coordinator;
    MinerLedger ledger(path, "batch-hits");
    auto opt = options();
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = 3;
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::atomic<int> scans{0};
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next, const std::function<void()>&) {
        ++scans;
        if (count != 3) throw std::runtime_error("batch exceeds available queue capacity");
        if (!pool.wait_for_held_receive()) throw std::runtime_error("receiver did not wait for batch");
        for (std::uint32_t i = 0; i < count; ++i)
            if (!next()) throw std::runtime_error("missing batch hit panel");
        return std::vector<int>(count, 0);
    };
    const auto compute = [&](const neuro::fullk::Input& input) {
        if (fail_last && input.signal_attempt == 2) throw std::runtime_error("last replay fault");
        return deferred_hit(input);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker};
    const bool ready = wait_until([&] { return stats.attempts >= 3 || stop.load(); }, 15000);
    const bool overflow = wait_until([&] { return scans > 1; }, 80);
    stop.store(true);
    const unsigned found = fail_last ? 2 : 3;
    const bool queued = pool.count_method("mining.submit") == 0;
    pool.hold_idle(false);
    worker.join();
    if (burst == SubmitBurst::traffic)
        require(pool.interleaved(), "input burst must neither monopolize reads nor be ignored");
    const unsigned sent = replace_after_ack ? 1 : found;
    const auto report = ledger.report_json();
    require(ready && queued && !overflow && scans == 1 && stats.found == found && stats.attempts == found &&
                stats.tiles == found * neuro::fullk::tile_count(opt.shape) && stats.accepted == sent &&
                stats.submits == sent && pool.count_method("mining.submit") == static_cast<int>(sent) &&
                stats.jobs == (replace_after_ack ? 2u : 1u) && stats.stale == found - sent &&
                !stats.unknown && !stats.rejected && !stats.unmatched_responses && stats.fatal == fail_last &&
                report_field(report, "all-hits", "next") == 3 && report_field(report, "all-hits", "uncertain") == 0,
            replace_after_ack ? "queued old shares escaped past a replacement already readable after the ACK"
                              : "verified finds must drain once each on stop or a later replay error");
}

void batch_early_submit(const fs::path& path, bool fail_later) {
    ScriptPool pool;
    pool.push(notify("early", easy_target()));
    pool.hold_idle(fail_later);
    Coordinator coordinator;
    MinerLedger ledger(path, "early");
    auto opt = options();
    if (!fail_later) opt.recv_timeout_ms = 1000;
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = opt.result_queue_cap = fail_later ? 4 : 2;
    std::atomic<bool> stop{false};
    EngineStats stats;
    Gate second;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next, const std::function<void()>&) {
        if (count != static_cast<std::uint32_t>(opt.max_attempts))
            throw std::runtime_error("expected a single all-hit batch");
        for (std::uint32_t i = 0; i < count; ++i)
            if (!next()) throw std::runtime_error("missing early-submit panel");
        return std::vector<int>(count, 0);
    };
    const auto compute = [&](const neuro::fullk::Input& input) {
        if (input.signal_attempt == 1) {
            second.mark();
            second.pass(); // StopJoin also releases this gate on any failed assertion.
        }
        if (fail_later && input.signal_attempt == 2) throw std::runtime_error("late replay fault");
        auto result = deferred_hit(input);
        // Publish the first hit while the consumer is inside a blocking receive.
        // The second replay stays gated until the first intent and ACK are checked.
        if (!fail_later && input.signal_attempt == 0 && !pool.arm_receive_probe())
            throw std::runtime_error("network thread never entered a blocking receive");
        return result;
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker, &second};
    const bool waiting = second.wait_finished(1, 15000);
    pool.hold_idle(false);
    require(waiting, "second replay did not reach the gate");
    const auto check_checkpoint = [&](int uncertain) {
        const auto copy = fs::path(path.string() + ".image");
        fs::copy_file(path, copy, fs::copy_options::overwrite_existing);
        MinerLedger image(copy, "early");
        const auto report = image.report_json();
        require(report_field(report, "early", "next") == opt.max_attempts &&
                    report_field(report, "early", "uncertain") == uncertain,
                "early publication lost the reserved prefix or durable share state");
    };
    require(wait_until([&] { return stats.submits == 1 || stop.load(); }, 5000) &&
                !stop.load() && pool.count_method("mining.submit") == 1 && pool.submit_has("\"id\":2,"),
            "first submit waited for the second replay");
    if (!fail_later)
        require(pool.receive_woken(), "first share waited for a receive timeout or incoming data");
    check_checkpoint(1);
    pool.push("{\"id\":2,\"result\":true}");
    require(wait_until([&] { return stats.accepted == 1 || stop.load(); }, 5000) &&
                !stop.load() && stats.accepted == 1 && stats.found == 1,
            "first ACK waited for the second replay");
    check_checkpoint(0);
    second.release_all();

    // In the failure case hold the second ACK until the third replay fails.
    // The verified prefix must still drain and the fourth slot must be closed.
    require(wait_until([&] { return stats.fatal || (stats.submits == 2 && (!fail_later || stop.load())); }, 15000)
                && !stats.fatal && pool.submit_has("\"id\":3,"),
            "second submit did not reach the drain");
    pool.push("{\"id\":3,\"result\":true}");
    require(wait_until([&] { return stats.accepted == 2 || stats.fatal; }, 5000) && stats.accepted == 2,
            "second ACK was lost during the drain");
    stop.store(true);
    pool.wake_receive();
    worker.join();
    require(stats.fatal == fail_later && stats.errors == (fail_later ? 1u : 0u) &&
                (!fail_later || stats.last_error.find("late replay fault") != std::string::npos) &&
                stats.attempts == 2 && stats.found == 2 && stats.submits == 2 && stats.accepted == 2 &&
                stats.tiles == 2 * neuro::fullk::tile_count(opt.shape) && !stats.unknown && !stats.stale &&
                !stats.unmatched_responses && pool.count_method("mining.submit") == 2,
            "early publication duplicated a result or hid a later failure");
    check_checkpoint(0);
    if (fail_later) {
        const int series = report_field(ledger.report_json(), "early", "series");
        require(series > 0, "missing failed batch series");
        for (std::uint32_t index : {2u, 3u}) {
            bool closed = false;
            try { ledger.finish(series, index, AttemptOutcome::miss); }
            catch (const std::runtime_error&) { closed = true; }
            require(closed, "late failure left a reserved attempt running");
        }
    }
}

void batch_invalid_tail(const fs::path& path) {
    ScriptPool pool;
    pool.push(notify("bad-tail", easy_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "bad-tail");
    auto opt = options();
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = opt.result_queue_cap = 3;
    std::atomic<bool> stop{false};
    EngineStats stats;
    int replays = 0;
    opt.scan_batch = [&](std::uint32_t count, const NextPanel& next, const std::function<void()>&) {
        if (count != 3 || !next() || !next() || !next())
            throw std::runtime_error("missing invalid-tail panel");
        return std::vector<int>{0, 0, static_cast<int>(neuro::fullk::tile_count(opt.shape))};
    };
    const auto compute = [&](const neuro::fullk::Input& input) {
        ++replays;
        return deferred_hit(input);
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stop.load(); }, 5000), "invalid last winner did not stop the batch");
    worker.join();
    require(stats.fatal && stats.errors == 1 && stats.last_error.find("outside grid") != std::string::npos &&
                replays == 0 && !stats.attempts && !stats.tiles && !stats.found && !stats.submits &&
                !pool.count_method("mining.submit") && report_field(ledger.report_json(), "bad-tail", "next") == 3,
            "invalid last winner admitted a prefix or lost the reserved batch");
}

void batch_failure(const fs::path& path, bool cancel) {
    ScriptPool pool;
    pool.push(notify("interrupted", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "batch-failure");
    auto opt = options();
    opt.defer_a_noise = opt.reserve_group = true;
    opt.result_queue_cap = 8;
    std::atomic<bool> stop{false};
    EngineStats stats;
    opt.scan_batch = [&](std::uint32_t, const NextPanel& next, const std::function<void()>&) {
        if (!next()) throw std::runtime_error("missing initial panel");
        if (!cancel) throw std::runtime_error("scan fault");
        stop.store(true);
        if (next()) throw std::runtime_error("scan ignored stop");
        return std::vector<int>{-1};
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stop.load(); }, 5000), "failed batch kept running");
    worker.join();
    require(report_field(ledger.report_json(), "interrupted", "next") == 8 && !stats.submits,
            "batch interruption changed the reserved prefix");
    const int series = report_field(ledger.report_json(), "interrupted", "series");
    for (std::uint32_t index = 0; index < 8; ++index) {
        bool closed = false;
        try { ledger.finish(series, index, AttemptOutcome::miss); }
        catch (const std::runtime_error&) { closed = true; }
        require(closed, "a reserved slot remained running after interruption");
    }
    if (cancel)
        require(!stats.fatal && stats.cancelled >= 7 && stats.attempts + stats.cancelled == 8,
                "cancelled batch inflated throughput or left a slot unaccounted");
    else
        require(stats.fatal && stats.errors == 1 && !stats.attempts && !stats.tiles &&
                    stats.last_error.find("scan fault") != std::string::npos,
                "batch backend failure must stop once without reporting throughput");
}

void uncertain_submit(const fs::path& path, bool fail_send) {
    ScriptPool pool;
    pool.push(notify("uncertain", easy_target()));
    if (fail_send) pool.fail_submit_once();
    Coordinator coordinator;
    MinerLedger ledger(path, "uncertain");
    auto opt = options();
    opt.max_attempts = 1;
    opt.ack_timeout_ms = 100;
    opt.defer_a_noise = fail_send;
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::thread worker([&] {
        run_miner(coordinator, ledger, pool, fail_send ? deferred_hit : neuro::fullk::reference, opt, stop, stats);
    });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stats.unknown == 1 && pool.count_method("mining.authorize") >= 2; }, 15000),
            "send failure or silent ACK must mark the intent uncertain and reconnect");
    stop.store(true);
    worker.join();
    require(pool.count_method("mining.submit") == 1 && stats.submits == (fail_send ? 0u : 1u),
            "a failed or uncertain send must not be repeated");
    require(stats.tiles == (fail_send ? neuro::fullk::tile_count(opt.shape) : 1u),
            "device hit scans the full grid, CPU hit scans the first tile");
    require(!stats.fatal && !stats.accepted && !stats.rejected && stats.unknown == 1 &&
            report_field(ledger.report_json(), "uncertain", "uncertain") == 1,
            "one lost intent must count exactly once in memory and on disk");
}

enum class FatalReply { accept, reject, loss, silent, storage, noise, queued, late };

struct FatalPool final : PoolTransport {
    using Clock = std::chrono::steady_clock;
    ScriptPool& pool;
    const FatalReply mode;
    const EngineStats& stats;
    const std::chrono::milliseconds timeout;
    Gate reading;
    Clock::time_point sent{}, closed{};
    bool crossed = false, lost = false;

    FatalPool(ScriptPool& inner, FatalReply reply, const EngineStats& counters, int ms)
        : pool(inner), mode(reply), stats(counters), timeout(ms) {}

    void connect() override { pool.connect(); }
    void wake_receive() noexcept override { pool.wake_receive(); }
    void send_line(std::string_view line) override {
        if (sent == Clock::time_point{} && line.find("mining.submit") != line.npos)
            sent = Clock::now();
        pool.send_line(line);
    }
    void close() noexcept override {
        if (closed == Clock::time_point{}) closed = Clock::now();
        pool.close();
    }
    std::optional<std::string> recv_line(int ms) override {
        if (stats.submits == 1 && !crossed &&
            ((mode == FatalReply::queued && ms == 0) || (mode == FatalReply::late && ms > 0))) {
            // Hold the empty pre-submit poll or the first blocking ACK read across failure.
            reading.mark();
            if (!wait_until([&] { return stats.fatal.load(); }, 5000))
                throw std::runtime_error("attempt did not fail during receive");
            crossed = Clock::now() < sent + timeout;
            if (mode == FatalReply::queued) {
                pool.push(R"({"id":2,"result":true})"); // Available only on the following read.
                return std::nullopt;
            }
            std::this_thread::sleep_until(sent + timeout + std::chrono::milliseconds(5));
            return R"({"id":2,"result":true})";
        }
        try { return pool.recv_line(ms); }
        catch (const std::runtime_error& error) {
            lost = std::string_view(error.what()) == "connection lost";
            throw;
        }
    }
};

void fatal_attempt_reply(const fs::path& path, FatalReply reply) {
    ScriptPool pool;
    pool.push(notify("fatal-reply", easy_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "fatal-reply");
    auto opt = options();
    opt.defer_a_noise = true;
    opt.ack_timeout_ms = reply == FatalReply::silent || reply == FatalReply::late ? 750 : 5000;
    opt.recv_timeout_ms = 8;
    opt.max_attempts = 4;
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0};
    EngineStats stats;
    FatalPool tap(pool, reply, stats, opt.ack_timeout_ms);
    const bool queued = reply == FatalReply::queued;
    const bool barrier = queued || reply == FatalReply::late;
    const int attempts = queued ? 3 : 2;
    Gate failing;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        if (++calls < attempts) return deferred_hit(input);
        failing.mark();
        failing.pass();
        throw std::runtime_error("injected attempt failure");
    };
    std::thread worker([&] { run_miner(coordinator, ledger, tap, compute, opt, stop, stats); });
    StopJoin join{stop, worker, &failing};
    require(failing.wait_finished(1, 5000), "failing attempt did not start");
    require(wait_until([&] { return stats.submits == 1; }, 2000), "first proof was not submitted");
    if (barrier) require(tap.reading.wait_finished(1, 5000), "expected receive did not start");
    const auto checkpoint = [&] {
        std::ifstream input(path, std::ios::binary);
        std::ostringstream data;
        data << input.rdbuf();
        require(input && data, "read fatal attempt checkpoint");
        return data.str();
    };
    const auto prior = reply == FatalReply::storage ? checkpoint() : std::string{};
    failing.release(1);
    require(wait_until([&] { return stats.fatal.load(); }, 5000), "attempt did not fail");
    if (reply == FatalReply::storage) {
        // Fatal is visible before finish(). Only its checkpoint can change
        // while the first reply is withheld. Fail the reply write, not finish.
        require(wait_until([&] { return checkpoint() != prior; }, 2000), "missing error checkpoint");
        require(fs::create_directory(path.string() + ".next"), "response checkpoint fault setup");
    }
    if (reply == FatalReply::loss) pool.fail_once();
    if (reply == FatalReply::noise) {
        pool.push(notify("replacement", miss_target()));
        pool.push(R"({"id":77,"result":true})");
    }
    if (reply == FatalReply::accept || reply == FatalReply::reject || reply == FatalReply::storage ||
        reply == FatalReply::noise)
        pool.push(std::string("{\"id\":2,\"result\":") + (reply == FatalReply::reject ? "false" : "true") + "}");
    worker.join();
    if (barrier) require(tap.crossed, "failure did not occur inside a live ACK window");
    if (reply == FatalReply::loss) require(tap.lost, "scripted connection loss was never received");
    if (reply == FatalReply::silent)
        require(tap.closed + std::chrono::milliseconds(10) >= tap.sent + tap.timeout,
                "silent connection closed before the original ACK deadline");
    const bool accepted = reply == FatalReply::accept || reply == FatalReply::noise || queued;
    const bool rejected = reply == FatalReply::reject;
    const bool uncertain = !accepted && !rejected;
    require(calls == attempts && stats.fatal && stats.errors == 1 && stats.connections == 1 && stats.jobs == 1 &&
                stats.submits == 1 && pool.count_method("mining.submit") == 1 &&
                stats.accepted == accepted && stats.rejected == rejected && stats.unknown == uncertain &&
                stats.unmatched_responses == static_cast<int>(reply == FatalReply::noise) &&
                ledger.healthy() == (reply != FatalReply::storage),
            "fatal attempt did not settle only the existing submission");
    require(stats.last_error.find("injected attempt failure") != std::string::npos,
            "response handling replaced the original attempt error");
    const auto report = ledger.report_json();
    const int next = report_field(report, "fatal-reply", "next");
    const int saved_uncertain = report_field(report, "fatal-reply", "uncertain");
    require(next == attempts && (reply == FatalReply::storage || saved_uncertain == static_cast<int>(uncertain)),
            "fatal attempt journal does not match the delivered response: next=" + std::to_string(next) +
                " uncertain=" + std::to_string(saved_uncertain) + " expected=" + std::to_string(uncertain) +
                " report=" + report);
    const fs::path recovered_path = path.string() + ".recovered";
    require(fs::copy_file(path, recovered_path), "cannot copy the closed fatal journal");
    MinerLedger reopened(recovered_path, "fatal-reply");
    auto job = parse_message(notify("fatal-reply", easy_target())).job;
    job.shape = {128, 128};
    job.connection = 1;
    const auto plan = reopened.claim(job);
    require(reopened.healthy() && plan.series == 1 && plan.index == static_cast<unsigned>(attempts) &&
                report_field(reopened.report_json(), "fatal-reply", "uncertain") == uncertain,
            "reopened fatal journal changed the consumed prefix or certainty");
}

void fatal_compute(const fs::path& path) {
    ScriptPool pool;
    pool.push(notify("broken", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "broken");
    auto opt = options();
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::atomic<int> calls{0};
    const auto compute = [&](const neuro::fullk::Input&) -> neuro::fullk::Result {
        ++calls;
        throw std::runtime_error("arithmetic fault");
    };
    std::thread worker([&] { run_miner(coordinator, ledger, pool, compute, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stop.load(); }, 5000), "failed backend left network running");
    worker.join();
    require(calls == 1 && stats.fatal && stats.errors == 1 && !stats.attempts && !stats.tiles &&
            stats.last_error.find("arithmetic fault") != std::string::npos,
            "failed backend must stop once without reporting throughput");
}

void fatal_ledger(const fs::path& path) {
    ScriptPool pool;
    Coordinator coordinator;
    MinerLedger ledger(path, "disk");
    auto opt = options();
    std::atomic<bool> stop{false};
    EngineStats stats;
    require(fs::create_directory(path.string() + ".next"), "checkpoint write fault setup");
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stop.load(); }, 5000), "checkpoint failure left compute thread waiting");
    worker.join();
    require(stats.fatal && stats.errors == 1 && !stats.attempts && !stats.connections,
            "failed checkpoint must not reconnect or start mining");
}

struct Socket {
    int fd = -1;
    explicit Socket(int value = -1) : fd(value) {}
    Socket(const Socket&) = delete;
    Socket& operator=(const Socket&) = delete;
    Socket(Socket&& other) noexcept : fd(other.fd) { other.fd = -1; }
    ~Socket() {
        if (fd < 0) return;
#ifdef _WIN32
        closesocket(fd);
#else
        ::close(fd);
#endif
    }
};

void send_all(int fd, const std::string& bytes) {
    std::size_t at = 0;
    while (at < bytes.size()) {
#ifdef _WIN32
        const int wrote = ::send(fd, bytes.data() + at, static_cast<int>(bytes.size() - at), 0);
#else
        const auto wrote = ::send(fd, bytes.data() + at, bytes.size() - at, 0);
#endif
        if (wrote <= 0) throw std::runtime_error("test peer send failed");
        at += static_cast<std::size_t>(wrote);
    }
}

std::string read_line(int fd) {
    std::string line;
    char byte = 0;
    while (line.size() < 65536) {
#ifdef _WIN32
        const int got = ::recv(fd, &byte, 1, 0);
#else
        const auto got = ::recv(fd, &byte, 1, 0);
#endif
        if (got <= 0) break;
        line.push_back(byte);
        if (byte == '\n') break;
    }
    return line;
}

void tcp_framing(const fs::path& path) {
#ifdef _WIN32
    WSADATA data{};
    require(WSAStartup(MAKEWORD(2, 2), &data) == 0, "winsock");
#endif
    Socket listener(::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP));
    require(listener.fd >= 0, "listen socket");
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = 0;
    require(::bind(listener.fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == 0, "bind");
    require(::listen(listener.fd, 1) == 0, "listen");
    socklen_t length = sizeof(address);
    require(::getsockname(listener.fd, reinterpret_cast<sockaddr*>(&address), &length) == 0, "port");
    const int port = ntohs(address.sin_port);
    std::atomic<bool> saw_newline{false};
    std::atomic<bool> saw_authorize{false};
    struct PeerJoin {
        std::thread& peer;
        Socket& listener;
        ~PeerJoin() {
            if (listener.fd >= 0) {
#ifdef _WIN32
                shutdown(listener.fd, SD_BOTH);
#else
                ::shutdown(listener.fd, SHUT_RDWR);
#endif
            }
            if (peer.joinable()) peer.join();
        }
    };
    std::thread peer([&] {
        Socket client(::accept(listener.fd, nullptr, nullptr));
        if (client.fd < 0) return;
        const auto line = read_line(client.fd);
        saw_newline.store(!line.empty() && line.back() == '\n');
        saw_authorize.store(line.find("\"method\":\"mining.authorize\"") != std::string::npos);
        send_all(client.fd, "{\"id\":1,\"result\":true,\"type\":\"v2\"}\n");
        send_all(client.fd, notify("tcp-job", miss_target()) + "\n");
        while (!read_line(client.fd).empty()) {}
    });
    PeerJoin peer_join{peer, listener};
    Coordinator coordinator;
    MinerLedger ledger(path, "tcp");
    PoolSession pool(SessionConfig{"127.0.0.1", port, false});
    auto opt = options();
    opt.pool_host = "127.0.0.1";
    opt.max_attempts = 2;
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return stats.attempts.load() >= 2 && stats.jobs.load() >= 1; }, 15000), "tcp work");
    stop.store(true);
    join.worker.join();
    peer.join();
    require(saw_newline.load() && saw_authorize.load(), "tcp authorize is one newline frame");
    require(stats.submits.load() == 0, "tcp misses are not submits");
}

void kryptex_accounts() {
    require(kryptex_authorize_wallet("example.kryptex.network", "testwallet", "rig") == "testwallet.rig",
            "plain kryptex wallet");
    require(kryptex_authorize_wallet("EXAMPLE.KRYPTEX.NETWORK", "login.name", "rig") == "login.name.rig",
            "dotted kryptex login");
    require(kryptex_authorize_wallet("example.kryptex.network", "login.name.rig", "rig") == "login.name.rig",
            "worker already appended");
    require(kryptex_authorize_wallet("example.kryptex.network", "login.name.rigextra", "rig") == "login.name.rigextra.rig",
            "a different dotted suffix is not the worker");
    require(kryptex_authorize_wallet("example.kryptex.network", "login.name", "") == "login.name",
            "empty worker stays unchanged");
    require(kryptex_authorize_wallet("example.kryptex.network", "solo:login.name", "rig") == "solo:login.name.rig",
            "solo prefix stays in front");
    require(kryptex_authorize_wallet("example.kryptex.network", "solo:login.name.rig", "rig") == "solo:login.name.rig",
            "solo worker is not duplicated");
    require(kryptex_authorize_wallet("pool.example", "login.name", "rig") == "login.name",
            "another pool does not append");
    require(kryptex_authorize_wallet("pool.example", "testwallet", "rig") == "testwallet",
            "another pool keeps a plain wallet");
    require(kryptex_authorize_wallet("example.kryptex.network", "acct/rig", "") == "acct.rig",
            "slash record becomes account.worker");
    require(kryptex_authorize_wallet("example.kryptex.network", "acct/rig", "rig") == "acct.rig",
            "matching slash worker is not duplicated");
    require(kryptex_authorize_wallet("example.kryptex.network", "login.name/rig", "") == "login.name.rig",
            "dotted login keeps its dots through the slash");
    const auto split = kryptex_identity("example.kryptex.network", "acct/rig", "");
    require(split.login == "acct" && split.worker == "rig", "slash record fills the worker field");
    require(kryptex_authorize_wallet("pool.example", "acct/rig", "") == "acct/rig",
            "another pool does not split a slash");
    bool ambiguous = false;
    try {
        (void)kryptex_authorize_wallet("example.kryptex.network", "acct/rig", "other");
    } catch (const std::invalid_argument&) {
        ambiguous = true;
    }
    require(ambiguous, "a different worker beside the slash is refused");
    ambiguous = false;
    try {
        (void)kryptex_authorize_wallet("example.kryptex.network", "acct/rig/extra", "");
    } catch (const std::invalid_argument&) {
        ambiguous = true;
    }
    require(ambiguous, "a second slash is refused");
}

void slash_reaches_authorize(const fs::path& path) {
    ScriptPool pool;
    pool.push(notify("job-slash", miss_target()));
    Coordinator coordinator;
    MinerLedger ledger(path, "slash");
    auto opt = options();
    opt.wallet = "acct/rig";
    opt.worker.clear();
    opt.max_attempts = 1;
    std::atomic<bool> stop{false};
    EngineStats stats;
    std::thread worker([&] { run_miner(coordinator, ledger, pool, miss_result, opt, stop, stats); });
    StopJoin join{stop, worker};
    require(wait_until([&] { return pool.count_method("mining.authorize") >= 1; }, 5000),
            "slash record did not authorize");
    stop.store(true);
    join.worker.join();
    require(pool.authorize_has("\"wallet\":\"acct.rig\""), "live path sends account.worker");
    require(pool.authorize_has("\"worker\":\"rig\""), "live path keeps the worker field");
    require(!pool.authorize_has("acct/rig"), "live path does not send the slash record");
    require(!pool.authorize_has("acct/rig.rig"), "live path does not duplicate the worker");
}

void tls_capability() {
#ifdef NEURO_TEST_OPENSSL
    require(PoolSession::tls_linked(), "this build must link OpenSSL");
#elif !defined(_WIN32)
    require(!PoolSession::tls_linked(), "this Linux build must not claim a TLS stack");
    bool refused = false;
    try {
        PoolSession session(SessionConfig{"127.0.0.1", 9, true});
        session.connect();
    } catch (const std::exception& error) {
        refused = std::string(error.what()).find("refusing to skip certificate verification") != std::string::npos;
    }
    require(refused, "TLS without a verifier must fail closed");
#else
    require(PoolSession::tls_linked(), "Windows build links Schannel");
#endif
}

} // namespace

#ifdef NEURO_TEST_PROOF_DRAIN
#include "proof_drain_symbols.hpp"
#include "proof_drain.inc"
#else
int main() {
    try {
        TemporaryDirectory dir;
        double seconds = 0;
        std::uint64_t attempts = 0;
        series_and_overhead(dir.root / "series.ledger", seconds, attempts);
        const double rate = seconds > 0 ? static_cast<double>(attempts) / seconds : 0;
        std::cout << "control overhead: " << attempts << " attempts in " << seconds
                  << " s, " << rate
                  << " attempts/s, journal and scripted network on, not a hashrate\n";
        job_change_and_return(dir.root / "jobs.ledger");
        drop_before_submit(dir.root / "drop.ledger");
        restart_continues(dir.root / "restart.ledger");
        kryptex_accounts();
        slash_reaches_authorize(dir.root / "slash.ledger");
        lost_ack_is_not_resent(dir.root / "proof.ledger");
        delayed_share_at_rollover(dir.root / "boundary.ledger");
        controlled_compact(dir.root / "controlled.ledger");
        drain_events(dir.root / "drain.ledger", DrainResult::success);
        drain_events(dir.root / "hit-drain.ledger", DrainResult::success, true);
        drain_events(dir.root / "hit-resume-io.ledger", DrainResult::success, true, 2);
        drain_events(dir.root / "hit-drain-io.ledger", DrainResult::success, true, 3);
        drain_events(dir.root / "miss-resume-io.ledger", DrainResult::success, false, 2);
        drain_events(dir.root / "cancel-resume-io.ledger", DrainResult::replaced, false, 2);
        drain_full_queue(dir.root / "full-drain.ledger");
        drain_events(dir.root / "failed-drain.ledger", DrainResult::exception);
        drain_events(dir.root / "invalid-drain.ledger", DrainResult::invalid_buffers);
        for (const auto event : {PauseEvent::cold, PauseEvent::missing, PauseEvent::expired})
            for (const bool release : {false, true})
                manual_pause_control(dir.root / ("paused-" + std::to_string(int(event)) +
                                     (release ? "-release" : "-resident")), event, release);
        batch_guards(dir.root / "batch-guards.ledger");
        static_assert(batch_capacity({1024, 8192}) == 8 && batch_capacity({1536, 5120}) == 32);
        batch_prefix(dir.root / "batch-prefix.ledger", 8, {8, 8, 8, 8, 8, 8, 8, 3, 8, 1});
        batch_prefix(dir.root / "batch-16.ledger", 16, {16, 16, 16, 11, 9});
        batch_prefix(dir.root / "batch-32.ledger", 48, {32, 27, 9});
        // Same queue capacity 48 and restored prefix for widths 1 and 16;
        // width 32 must not enlarge a smaller 16-slot queue.
        batch_prefix(dir.root / "batch-q48-width1.ledger", 48, std::vector<std::uint32_t>(68, 1), 1);
        batch_prefix(dir.root / "batch-q48-width16.ledger", 48, {16, 16, 16, 11, 9}, 16);
        batch_prefix(dir.root / "batch-q48-width32.ledger", 48, {32, 27, 9}, 32);
        batch_prefix(dir.root / "batch-q16-width32.ledger", 16, {16, 16, 16, 11, 9}, 32);
        batch_dispatch(dir.root / "dispatch-cancel.ledger", DispatchCase::cancel);
        batch_dispatch(dir.root / "dispatch-empty.ledger", DispatchCase::empty);
        batch_dispatch(dir.root / "dispatch-invalid.ledger", DispatchCase::invalid);
        batch_dispatch(dir.root / "dispatch-error.ledger", DispatchCase::scanner_fault);
        batch_dispatch(dir.root / "dispatch-observer.ledger", DispatchCase::observer_fault);
        batch_before_wait(dir.root / "batch-window.ledger", 513);
        batch_before_wait(dir.root / "batch-capped.ledger", 64);
        batch_before_wait(dir.root / "batch-unlimited.ledger", 0);
        batch_hits(dir.root / "batch-hits.ledger", false);
        batch_hits(dir.root / "batch-hit-error.ledger", true);
        batch_hits(dir.root / "batch-ack-notify.ledger", false, SubmitBurst::replace);
        batch_hits(dir.root / "batch-traffic.ledger", false, SubmitBurst::traffic);
        batch_early_submit(dir.root / "batch-early.ledger", false);
        batch_early_submit(dir.root / "batch-early-error.ledger", true);
        batch_invalid_tail(dir.root / "batch-invalid-tail.ledger");
        batch_failure(dir.root / "batch-cancel.ledger", true);
        batch_failure(dir.root / "batch-error.ledger", false);
        first_job_timeout(dir.root / "first-job.ledger");
        uncertain_submit(dir.root / "timeout.ledger", false);
        uncertain_submit(dir.root / "send.ledger", true);
        fatal_compute(dir.root / "compute.ledger");
        fatal_attempt_reply(dir.root / "fatal-accept.ledger", FatalReply::accept);
        fatal_attempt_reply(dir.root / "fatal-reject.ledger", FatalReply::reject);
        fatal_attempt_reply(dir.root / "fatal-loss.ledger", FatalReply::loss);
        fatal_attempt_reply(dir.root / "fatal-silent.ledger", FatalReply::silent);
        fatal_attempt_reply(dir.root / "fatal-storage.ledger", FatalReply::storage);
        fatal_attempt_reply(dir.root / "fatal-noise.ledger", FatalReply::noise);
        fatal_attempt_reply(dir.root / "fatal-queued.ledger", FatalReply::queued);
        fatal_attempt_reply(dir.root / "fatal-late.ledger", FatalReply::late);
        fatal_ledger(dir.root / "disk.ledger");
        tcp_framing(dir.root / "tcp.ledger");
        tls_capability();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
    std::cout << "miner engine checks: " << checks << '\n';
    return 0;
}
#endif
