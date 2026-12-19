// SPDX-License-Identifier: MIT
#pragma once
// Private shared fixture for the two single-issuer, synthetic miss probes.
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

constexpr char generation[] = "0123456789abcdef0123456789abcdef";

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

struct Event {
    std::string line;
    std::int64_t sync;
    std::uint64_t attempts, misses, tiles, cancelled;
    int computes;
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

std::int64_t verify_frames(const Owner& owner, const std::vector<Event>& frames,
                           std::int64_t expected_tiles, std::int64_t callback_mark,
                           bool missing = false, std::int64_t earliest_seen = 0,
                           std::int64_t cancel_entry = 0) {
    require(frames.size() == (missing ? 2u : 3u), "wrong number of event writes");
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
            admitted <= callback_mark && callback_mark <= done &&
            done <= resume.sync && resume.sync <= hold.before && hold.before <= hold.after,
            "resume, callback completion or HOLD order differs");
    if (missing) return 0;
    const auto& drain = frames[2];
    const auto [seen, admit, submit, complete, ack, tiles] =
        fields<6>(drain.line, "NDRAIN2 3", suffix);
    require(admit == admitted && complete == done && admitted <= submit &&
            submit <= callback_mark && hold.after <= seen && earliest_seen <= seen &&
            seen <= ack && ack <= drain.sync && (!cancel_entry || drain.sync <= cancel_entry),
            "drain did not identify this completion in order");
    require(tiles == expected_tiles && drain.tiles == static_cast<std::uint64_t>(tiles) &&
            drain.attempts == 1 && drain.misses == 1 && drain.computes == 1 && !drain.cancelled,
            "wire tiles or counters at drain differ");
    return tiles;
}

EngineOptions miss_options(InferenceGate& gate, int cols, int max_attempts) {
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
    options.max_attempts = max_attempts;
    options.defer_a_noise = true;
    options.reserve_group = true;
    options.gate = &gate;
    return options;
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

void append_recovery(std::ostringstream& out, MinerLedger& reopened, int cols,
                     std::uint32_t next_index, const std::string& label) {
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
}

} // namespace
