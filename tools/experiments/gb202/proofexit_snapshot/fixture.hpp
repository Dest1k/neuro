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

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
using namespace neuro::wire;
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

} // namespace
