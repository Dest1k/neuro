// SPDX-License-Identifier: MIT
#include "neuro/miner_engine.hpp"
#include "neuro/pool_wire.hpp"
#include "cp_json_text.hpp"

#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cctype>
#include <deque>
#include <stdexcept>
#include <thread>
#include <utility>
#include <vector>

namespace neuro::host {

namespace {
bool ends_with_text(std::string_view value, std::string_view suffix) {
    return value.size() >= suffix.size() &&
           value.compare(value.size() - suffix.size(), suffix.size(), suffix) == 0;
}
} // namespace

namespace {
bool kryptex_host(std::string_view host) {
    std::string lowered(host);
    for (char& c : lowered)
        c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return lowered.find("kryptex") != std::string::npos;
}
} // namespace

KryptexIdentity kryptex_identity(std::string_view host, std::string_view wallet,
                                 std::string_view worker) {
    KryptexIdentity identity{std::string(wallet), std::string(worker)};
    if (!kryptex_host(host)) return identity;
    const auto slash = identity.login.find('/');
    if (slash == std::string::npos) return identity;
    if (identity.login.find('/', slash + 1) != std::string::npos || identity.worker.find('/') != std::string::npos)
        throw std::invalid_argument("kryptex login/worker record is ambiguous");
    const std::string left = identity.login.substr(0, slash);
    const std::string right = identity.login.substr(slash + 1);
    if (left.empty() || right.empty() || (!identity.worker.empty() && identity.worker != right))
        throw std::invalid_argument("kryptex login/worker record is ambiguous");
    identity.login = left;
    identity.worker = right;
    return identity;
}

std::string kryptex_authorize_wallet(std::string_view host, std::string_view wallet,
                                     std::string_view worker) {
    const auto identity = kryptex_identity(host, wallet, worker);
    if (identity.worker.empty() || !kryptex_host(host)) return identity.login;
    const std::string suffix = std::string(".") + identity.worker;
    if (ends_with_text(identity.login, suffix)) return identity.login;
    return identity.login + suffix;
}

std::string submit_message(int id, std::string_view job_id, std::string_view plain_proof_b64,
                           bool gzip) {
    const auto proof = wire::proof_wire_payload(plain_proof_b64, gzip);
    return "{\"jsonrpc\":\"2.0\",\"id\":" + std::to_string(id) +
           ",\"method\":\"mining.submit\",\"params\":{\"job_id\":\"" +
           cp_json_escape(std::string(job_id).c_str()) + "\",\"plain_proof\":\"" +
           cp_json_escape(proof.c_str()) + "\",\"hs\":0}}";
}

namespace {
struct Item {
    Result result;
    std::uint64_t series = 0;
    std::uint32_t index = 0;
};
struct Pending {
    int request = 0;
    std::uint64_t series = 0;
    std::uint32_t index = 0;
};
struct Live {
    bool have = false;
    std::uint64_t generation = 0;
    Ticket ticket;
};

void set_phase(EngineStats& stats, const char* phase) {
    std::lock_guard<std::mutex> lock(stats.text_mu);
    stats.phase = phase;
}
void scrub_secret(std::string& message, const std::string& secret) {
    if (secret.size() < 3) return;
    const std::string replacement = "pool error";
    for (auto at = message.find(secret); at != std::string::npos; at = message.find(secret, at + replacement.size()))
        message.replace(at, secret.size(), replacement);
}
void note_error(EngineStats& stats, const EngineOptions& options, std::string message) {
    if (!options.password.empty() && options.password != "x") scrub_secret(message, options.password);
    scrub_secret(message, options.wallet);
    scrub_secret(message, options.worker);
    try {
        const auto identity = kryptex_identity(options.pool_host, options.wallet, options.worker);
        scrub_secret(message, identity.login);
        scrub_secret(message, identity.worker);
        scrub_secret(message, kryptex_authorize_wallet(options.pool_host, identity.login, identity.worker));
    } catch (const std::invalid_argument&) {
    }
    if (message.size() > 180) message.resize(180);
    for (char& c : message)
        if (c == '\n' || c == '\r') c = ' ';
    std::lock_guard<std::mutex> lock(stats.text_mu);
    stats.last_error = std::move(message);
}
void sleep_ms(int ms, const std::atomic<bool>& stop) {
    if (ms < 1) ms = 1;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(ms);
    while (!stop.load(std::memory_order_relaxed) && std::chrono::steady_clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
}

std::string authorize_line(int id, const EngineOptions& options) {
    const auto identity = kryptex_identity(options.pool_host, options.wallet, options.worker);
    const auto wallet = kryptex_authorize_wallet(options.pool_host, identity.login, identity.worker);
    return "{\"jsonrpc\":\"2.0\",\"id\":" + std::to_string(id) +
           ",\"method\":\"mining.authorize\",\"params\":{\"wallet\":\"" +
           cp_json_escape(wallet.c_str()) + "\",\"worker\":\"" +
           cp_json_escape(identity.worker.c_str()) + "\",\"agent\":\"" +
           cp_json_escape(options.agent.c_str()) + "\",\"password\":\"" +
           cp_json_escape(options.password.c_str()) + "\",\"type\":\"v2\"}}";
}
std::string submit_line(int id, const Share& share, bool gzip) {
    if (!share.ticket.job) throw std::logic_error("submit missing job");
    return submit_message(id, share.ticket.job->job_id, share.proof_b64, gzip);
}

AttemptOutcome outcome_of(Status status) {
    if (status == Status::found) return AttemptOutcome::found;
    if (status == Status::miss) return AttemptOutcome::miss;
    if (status == Status::cancelled) return AttemptOutcome::cancelled;
    return AttemptOutcome::error;
}
} // namespace

void run_miner(Coordinator& coordinator, MinerLedger& ledger, wire::PoolTransport& pool,
               const Compute& compute, const EngineOptions& options, std::atomic<bool>& stop,
               EngineStats& stats) {
    if (options.result_queue_cap < 1) throw std::invalid_argument("result queue cap");
    std::mutex live_mu;
    Live live;
    std::mutex queue_mu;
    std::condition_variable queue_cv;
    std::deque<Item> queue;
    std::atomic<bool> compute_done{false};

    std::thread compute_thread([&] {
        std::uint64_t aligned = 0;
        try {
            while (!stop.load(std::memory_order_relaxed)) {
                if (options.max_attempts > 0 &&
                    stats.attempts.load(std::memory_order_relaxed) >=
                        static_cast<std::uint64_t>(options.max_attempts))
                    break;
                Ticket ticket;
                {
                    std::lock_guard<std::mutex> lock(live_mu);
                    if (live.have) ticket = live.ticket;
                }
                if (!ticket.job) {
                    set_phase(stats, "ожидание работы");
                    sleep_ms(options.recv_timeout_ms, stop);
                    continue;
                }
                if (!coordinator.current(ticket)) continue;
                MinerPlan plan;
                try {
                    plan = ledger.claim(*ticket.job);
                } catch (const std::exception& error) {
                    note_error(stats, options, error.what());
                    set_phase(stats, "журнал");
                    sleep_ms(200, stop);
                    continue;
                }
                if (!coordinator.current(ticket)) continue;
                try {
                    if (plan.index == 0 && coordinator.series_complete(ticket))
                        coordinator.open_series(ticket);
                    else if (ticket.generation != aligned && plan.index > 0) {
                        coordinator.restore_progress(ticket, plan.seed, plan.index);
                        aligned = ticket.generation;
                    } else if (ticket.generation != aligned) {
                        aligned = ticket.generation;
                    }
                    ledger.reserve_attempt(plan.series, plan.index);
                } catch (const std::exception& error) {
                    note_error(stats, options, error.what());
                    sleep_ms(50, stop);
                    continue;
                }
                set_phase(stats, "счёт");
                const auto result = coordinator.run_attempt(ticket, plan.seed, plan.index, compute, {},
                                                            options.defer_a_noise);
                try {
                    ledger.finish(plan.series, plan.index, outcome_of(result.status));
                } catch (const std::exception& error) {
                    note_error(stats, options, error.what());
                    break;
                }
                stats.attempts.fetch_add(1, std::memory_order_relaxed);
                stats.tiles.fetch_add(result.tiles_scanned, std::memory_order_relaxed);
                if (result.status == Status::miss) stats.misses.fetch_add(1, std::memory_order_relaxed);
                else if (result.status == Status::cancelled)
                    stats.stale.fetch_add(1, std::memory_order_relaxed);
                else if (result.status == Status::error)
                    note_error(stats, options, result.error.empty() ? "attempt failed" : result.error);
                else if (result.status == Status::found) {
                    stats.found.fetch_add(1, std::memory_order_relaxed);
                    std::unique_lock<std::mutex> lock(queue_mu);
                    queue_cv.wait(lock, [&] {
                        return stop.load(std::memory_order_relaxed) ||
                               queue.size() < static_cast<std::size_t>(options.result_queue_cap);
                    });
                    if (stop.load(std::memory_order_relaxed) &&
                        queue.size() >= static_cast<std::size_t>(options.result_queue_cap))
                        break;
                    queue.push_back(Item{result, plan.series, plan.index});
                    lock.unlock();
                    queue_cv.notify_all();
                }
            }
        } catch (const std::exception& error) {
            note_error(stats, options, error.what());
        } catch (...) {
            note_error(stats, options, "compute stopped");
        }
        compute_done.store(true, std::memory_order_release);
        queue_cv.notify_all();
    });

    std::thread network_thread([&] {
        bool connected = false;
        bool authorized = false;
        bool gzip = false;
        std::uint64_t epoch = 0;
        int next_request = 2;
        int backoff = options.reconnect_min_ms > 0 ? options.reconnect_min_ms : 1;
        std::optional<double> confirmed;
        std::vector<Pending> pending;
        std::vector<wire::Message> early;
        const auto publish_job = [&](const wire::Message& message) {
            Job job = message.job;
            job.connection = epoch;
            job.gzip = gzip;
            job.shape = options.shape;
            const auto ticket = coordinator.publish(job);
            const auto generation = ticket.generation;
            std::lock_guard<std::mutex> lock(live_mu);
            if (live.have && generation == live.generation) {
                stats.duplicates.fetch_add(1, std::memory_order_relaxed);
                return;
            }
            live.ticket = ticket;
            live.generation = generation;
            live.have = true;
            stats.jobs.fetch_add(1, std::memory_order_relaxed);
            std::lock_guard<std::mutex> text(stats.text_mu);
            stats.job_id = job.job_id;
        };
        const auto fail_connection = [&](const std::string& message) {
            note_error(stats, options, message);
            if (!connected) return;
            const auto unmatched = pending.size();
            try { ledger.lose_connection(epoch); } catch (...) {}
            if (unmatched) stats.unknown.fetch_add(unmatched, std::memory_order_relaxed);
            pending.clear();
            coordinator.disconnect(epoch);
            try { pool.close(); } catch (...) {}
            connected = false;
            authorized = false;
            gzip = false;
            early.clear();
        };
        try {
            while (true) {
                if (stop.load(std::memory_order_relaxed) &&
                    compute_done.load(std::memory_order_acquire)) {
                    std::lock_guard<std::mutex> lock(queue_mu);
                    if (queue.empty()) break;
                }
                try {
                    if (!connected) {
                        if (stop.load(std::memory_order_relaxed) &&
                            compute_done.load(std::memory_order_acquire))
                            break;
                        set_phase(stats, "подключение");
                        epoch = ledger.next_connection();
                        pool.connect();
                        connected = true;
                        stats.connections.fetch_add(1, std::memory_order_relaxed);
                        set_phase(stats, "авторизация");
                        pool.send_line(authorize_line(1, options));
                        const auto deadline = std::chrono::steady_clock::now() +
                                              std::chrono::milliseconds(options.authorize_timeout_ms);
                        while (!authorized) {
                            if (std::chrono::steady_clock::now() > deadline)
                                throw std::runtime_error("authorize timed out");
                            auto line = pool.recv_line(options.recv_timeout_ms);
                            if (!line) continue;
                            auto message = wire::parse_message(*line, confirmed);
                            if (message.kind == wire::MessageKind::response && message.response.id == 1) {
                                if (!message.response.accepted)
                                    throw std::runtime_error("authorize rejected");
                                authorized = true;
                                gzip = message.response.gzip;
                                backoff = options.reconnect_min_ms > 0 ? options.reconnect_min_ms : 1;
                                set_phase(stats, "работа");
                            } else if (message.kind == wire::MessageKind::difficulty && message.difficulty > 0) {
                                confirmed = message.difficulty;
                            } else if (message.kind == wire::MessageKind::notify) {
                                early.push_back(std::move(message));
                            }
                        }
                        for (const auto& message : early) publish_job(message);
                        early.clear();
                    }
                    while (authorized) {
                        Item item;
                        bool have = false;
                        {
                            std::lock_guard<std::mutex> lock(queue_mu);
                            if (!queue.empty()) {
                                item = std::move(queue.front());
                                queue.pop_front();
                                have = true;
                            }
                        }
                        if (!have) break;
                        queue_cv.notify_all();
                        if (!coordinator.current(item.result.ticket)) {
                            try { ledger.finish(item.series, item.index, AttemptOutcome::discarded); }
                            catch (const std::exception& error) { note_error(stats, options, error.what()); }
                            stats.stale.fetch_add(1, std::memory_order_relaxed);
                            continue;
                        }
                        const int request = next_request++;
                        bool wrote = false;
                        bool sent = false;
                        const bool committed = coordinator.commit(item.result, [&](const Share& share) {
                            if (!share.ticket.job || share.ticket.job->connection != epoch) return false;
                            ledger.intent(item.series, item.index, epoch, request);
                            wrote = true;
                            pool.send_line(submit_line(request, share, gzip));
                            sent = true;
                            return true;
                        });
                        if (committed && sent) {
                            pending.push_back(Pending{request, item.series, item.index});
                            stats.submits.fetch_add(1, std::memory_order_relaxed);
                        } else if (wrote && !sent) {
                            ledger.uncertain(item.series, item.index);
                            stats.unknown.fetch_add(1, std::memory_order_relaxed);
                        } else {
                            stats.stale.fetch_add(1, std::memory_order_relaxed);
                        }
                    }
                    auto line = pool.recv_line(options.recv_timeout_ms);
                    if (!line) continue;
                    auto message = wire::parse_message(*line, confirmed);
                    if (message.kind == wire::MessageKind::difficulty) {
                        if (message.difficulty > 0) confirmed = message.difficulty;
                    } else if (message.kind == wire::MessageKind::notify) {
                        publish_job(message);
                    } else if (message.kind == wire::MessageKind::response) {
                        const auto found = std::find_if(pending.begin(), pending.end(), [&](const Pending& item) {
                            return item.request == message.response.id;
                        });
                        if (found == pending.end()) {
                            stats.unknown.fetch_add(1, std::memory_order_relaxed);
                        } else {
                            ledger.response(found->series, found->index, epoch, found->request,
                                            message.response.accepted);
                            if (message.response.accepted) stats.accepted.fetch_add(1, std::memory_order_relaxed);
                            else stats.rejected.fetch_add(1, std::memory_order_relaxed);
                            pending.erase(found);
                        }
                    }
                } catch (const std::exception& error) {
                    fail_connection(error.what());
                    if (stop.load(std::memory_order_relaxed) &&
                        compute_done.load(std::memory_order_acquire))
                        break;
                    set_phase(stats, "переподключение");
                    sleep_ms(backoff, stop);
                    const auto doubled = backoff > options.reconnect_max_ms / 2
                                             ? options.reconnect_max_ms
                                             : backoff * 2;
                    backoff = doubled > options.reconnect_max_ms ? options.reconnect_max_ms : doubled;
                }
            }
        } catch (const std::exception& error) {
            note_error(stats, options, error.what());
        } catch (...) {
            note_error(stats, options, "network stopped");
        }
        if (connected) {
            const auto unmatched = pending.size();
            try { ledger.lose_connection(epoch); } catch (...) {}
            if (unmatched) stats.unknown.fetch_add(unmatched, std::memory_order_relaxed);
            pending.clear();
            coordinator.disconnect(epoch);
            try { pool.close(); } catch (...) {}
        }
        set_phase(stats, "остановка");
        queue_cv.notify_all();
    });

    compute_thread.join();
    network_thread.join();
}

} // namespace neuro::host
