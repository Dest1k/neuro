// SPDX-License-Identifier: MIT
#include "neuro/miner_engine.hpp"
#include "proof_worker.hpp"
#include "neuro/attempt_profile.hpp"
#include "neuro/pool_wire.hpp"
#include "neuro/inference_gate.hpp"
#include "neuro/compute_suspend.hpp"
#include "cp_json_text.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cctype>
#include <deque>
#include <limits>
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
                           bool gzip, std::uint64_t hashes_per_second) {
    const auto proof = wire::proof_wire_payload(plain_proof_b64, gzip);
    return "{\"jsonrpc\":\"2.0\",\"id\":" + std::to_string(id) +
           ",\"method\":\"mining.submit\",\"params\":{\"job_id\":\"" +
           cp_json_escape(std::string(job_id).c_str()) + "\",\"plain_proof\":\"" +
           cp_json_escape(proof.c_str()) + "\",\"hs\":" + std::to_string(hashes_per_second) + "}}";
}

namespace {
using Clock = std::chrono::steady_clock;
using Milliseconds = std::chrono::milliseconds;

struct Item {
    Result result;
    std::uint64_t series = 0;
    std::uint32_t index = 0;
};
struct Pending {
    int request = 0;
    std::uint64_t series = 0;
    std::uint32_t index = 0;
    Clock::time_point deadline;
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
void note_error(EngineStats& stats, const EngineOptions& options, std::string message, bool fatal = false) {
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
    if (stats.fatal.load()) return;
    if (fatal) {
        stats.fatal.store(true);
        ++stats.errors;
    }
    stats.last_error = std::move(message);
}
// Network failures can be retried. A failed durable operation cannot.
struct LedgerFailure : std::runtime_error {
    using std::runtime_error::runtime_error;
};
template<class F>
auto persist(F operation) {
    try { return operation(); }
    catch (const std::exception& e) { throw LedgerFailure(e.what()); }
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
std::string submit_line(int id, const Share& share, bool gzip, std::uint64_t hs) {
    if (!share.ticket.job) throw std::logic_error("submit missing job");
    return submit_message(id, share.ticket.job->job_id, share.proof_b64, gzip, hs);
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
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    if (!options.gate || !options.gate->reports_drains() || !compute ||
        options.scan_batch || options.max_attempts != 0 || options.timing)
        throw std::invalid_argument("single decode attempt needs synchronous drain and stop");
#endif
    if (options.result_queue_cap < 1) throw std::invalid_argument("result queue cap");
    if (options.proof_worker) {
        if (!options.gate || !compute || options.scan_batch)
            throw std::invalid_argument("proof worker requires controlled synchronous compute");
        options.gate->enable_proof_service();
    }
    if (options.timing && (!options.gate || !compute || options.scan_batch))
        throw std::invalid_argument("attempt timing requires a controlled callback");
    if (options.scan_batch && (!options.defer_a_noise || !options.reserve_group || options.gate))
        throw std::invalid_argument("batch scanning requires standalone deferred CUDA and grouped reservations");
    const auto queue_cap = static_cast<std::size_t>(options.result_queue_cap);
    std::mutex work_mu;
    Live live;
    std::condition_variable work_cv;
    std::deque<Item> queue;
    std::atomic<bool> compute_done{false};
    // Only an attempt failure may wait for replies. A fatal persistence or
    // transport failure can end that wait, never reopen it or replace its cause.
    enum class Failure { none, replies_only, abort };
    std::atomic<Failure> failure{Failure::none};
    // Written by the compute thread and reported after the network drain.
    std::string deferred_error;
    const auto fail = [&](const std::string& reason, Failure mode = Failure::abort) {
        auto expected = Failure::none;
        if (failure.compare_exchange_strong(expected, mode))
            note_error(stats, options, reason, true);
        else if (mode == Failure::abort)
            failure.store(Failure::abort);
        stop.store(true);
        work_cv.notify_all();
        pool.wake_receive();
    };
    const auto work_deadline = [&](Milliseconds timeout) {
        const auto fallback = Clock::now() + timeout;
        return options.gate ? options.gate->control_deadline(fallback) : fallback;
    };
    // The console's stop flag and control input can change without notifying this condition.
    const auto wait_for_work = [&](std::unique_lock<std::mutex>& lock, auto ready) {
        while (!stop.load() && !ready()) {
            work_cv.wait_until(lock, work_deadline(Milliseconds(options.gate ? 30 : 100)));
            if (options.gate) {
                lock.unlock();
                options.gate->service_control();
                lock.lock();
            }
        }
    };

    std::thread compute_thread([&] {
        auto* const profile = options.timing;
        std::uint64_t aligned = 0;
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
        bool preparation_spent = false, pulse_ready = false;
#endif
        const std::function<bool()> allow_launch = [&] {
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
            if (!pulse_ready) return false;
#endif
            if (profile) profile->mark(AttemptProfile::ready);
            return !stop.load() &&
                   (!options.gate || options.gate->admit_prepared(profile ? &profile->read_ns : nullptr));
        };
        try {
            std::unique_ptr<ProofWorker> proofs;
            if (options.proof_worker)
                proofs = std::make_unique<ProofWorker>([gate = options.gate]{ gate->service_proof(); });
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
            constexpr bool direct_gate_control = true;
#elif defined(NEURO_BTENGINE57) && NEURO_BTENGINE57 == 1
            const bool direct_gate_control = !proofs && options.gate && options.gate->reports_drains() &&
                                             options.defer_a_noise && !profile && !options.scan_batch;
#else
            constexpr bool direct_gate_control = false;
#endif
            Checkpoint proof_timing;
            if (profile) {
                profile->hits.reserve(AttemptProfile::hit_limit);
                proof_timing = [profile](Stage stage, const Ticket&) {
                    using Clock = AttemptProfile::Clock;
                    auto& hit = profile->pending;
                    switch (stage) {
                    case Stage::before_proof: hit.before_proof = Clock::now(); break;
                    case Stage::after_proof: hit.after_proof = Clock::now(); break;
                    case Stage::after_verify: hit.after_verify = Clock::now(); break;
                    default: break;
                    }
                };
            }
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
            // No compute lease, job, ledger or queue lock spans this wait.
            // The coordinator checks the ticket again on return.
            proof_timing = [&](Stage stage, const Ticket&) {
                if (stage == Stage::before_compute && !stop.load() &&
                    !compute_suspended() && options.gate->signal_prepared())
                    pulse_ready = options.gate->wait(stop);
            };
#endif
            // Admission is rechecked after preparation. Start accounting
            // there so slow CPU setup or disk I/O cannot consume a grant.
            Compute paced;
            if (options.gate && compute) {
                paced = [&](const fullk::Input& input) {
                    if (profile) profile->mark(AttemptProfile::submitted);
                    const auto begin = options.gate->begin_compute();
                    auto output = compute(input);
                    const auto done = options.gate->finish(begin);
                    if (profile) {
                        profile->pending.done = done;
                        profile->mark(AttemptProfile::completed);
                    }
                    return output;
                };
            }
            const auto& arithmetic = paced ? paced : compute;
            while (!stop.load(std::memory_order_relaxed)) {
                if (options.max_attempts > 0 &&
                    stats.attempts.load(std::memory_order_relaxed) >=
                        static_cast<std::uint64_t>(options.max_attempts))
                    break;
                if (compute_suspended()) {
                    if (options.gate) options.gate->service_control();
                    std::this_thread::sleep_until(work_deadline(Milliseconds(15)));
                    continue;
                }
                if (profile) profile->mark(AttemptProfile::start);
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
                // Keep servicing HOLD after the attempt until supervisor stop.
                if (preparation_spent || !options.gate->warm_hold()) {
                    options.gate->service_control();
                    std::this_thread::sleep_until(work_deadline(Milliseconds(3)));
                    continue;
                }
#else
                if (options.gate && !options.gate->wait(stop)) break;
#endif
                if (profile) profile->mark(AttemptProfile::granted);
                Ticket ticket;
                {
                    std::unique_lock<std::mutex> lock(work_mu);
                    if (options.gate && !live.have) {
                        // Recheck memory pressure even if the pool is offline.
                        work_cv.wait_until(lock, work_deadline(Milliseconds(30)));
                        continue;
                    }
                    wait_for_work(lock, [&] { return live.have; });
                    if (stop.load()) break;
                    ticket = live.ticket;
                }
                if (!coordinator.current(ticket)) continue;
                const auto plan = ledger.claim(*ticket.job, options.reserve_group, bool(options.scan_batch));
                const bool rollover = plan.index == 0 && coordinator.series_complete(ticket);
                std::uint32_t count = 1;
                if (rollover || options.scan_batch) {
                    // The consumer keeps the item queued until commit has sealed
                    // the intent. ACKs need only the ledger, not the old seed.
                    std::unique_lock<std::mutex> lock(work_mu);
                    wait_for_work(lock, [&] {
                        return (rollover ? queue.empty() : queue.size() < queue_cap) ||
                               !live.have || live.generation != ticket.generation;
                    });
                    if (stop.load()) break;
                    if (options.scan_batch) {
                        if (!live.have || live.generation != ticket.generation) continue;
                        // Only this thread adds to the queue. Even a stop during
                        // the scan cannot force us to discard a verified result.
                        count = std::min({batch_limit, pearl::max_attempts - plan.index,
                                          static_cast<std::uint32_t>(queue_cap - queue.size())});
                        if (options.max_attempts > 0) {
                            const auto done = stats.attempts.load(std::memory_order_relaxed);
                            count = std::min(count, static_cast<std::uint32_t>(options.max_attempts - done));
                        }
                    }
                }
                if (!coordinator.current(ticket) || compute_suspended() || stop.load() ||
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
                    !options.gate->warm_hold()) continue;
                preparation_spent = true;
#else
                    (options.gate && !options.gate->permitted(rollover && options.reserve_group))) continue;
#endif
                try {
                    if (rollover) coordinator.open_series(ticket);
                    else if (ticket.generation != aligned && plan.index > 0)
                        coordinator.restore_progress(ticket, plan.seed, plan.index);
                    aligned = ticket.generation;
                } catch (const std::invalid_argument&) {
                    if (!coordinator.current(ticket)) continue;
                    throw;
                }
                const auto completed_tiles = [&](const Result& result) {
                    // CUDA scans the entire grid using atomicMin. The scalar
                    // scanner stops at the first qualifying tile.
                    return options.defer_a_noise ? fullk::tile_count(ticket.job->shape)
                                                 : result.tiles_scanned;
                };
                const auto finish = [&](std::uint32_t index, const Result& result,
                                        bool tiles_published = false) {
                    if (profile && result.status == Status::found)
                        profile->pending.ledger_begin = AttemptProfile::Clock::now();
                    ledger.finish(plan.series, index, outcome_of(result.status));
                    if (profile && result.status == Status::found)
                        profile->pending.ledger_end = AttemptProfile::Clock::now();
                    if (result.status == Status::error) return;
                    if (result.status == Status::cancelled) {
                        stats.cancelled.fetch_add(1, std::memory_order_relaxed);
                        return;
                    }
                    if (result.status == Status::miss) {
                        stats.misses.fetch_add(1, std::memory_order_relaxed);
                    } else {
                        stats.found.fetch_add(1, std::memory_order_relaxed);
                        std::unique_lock<std::mutex> lock(work_mu);
                        wait_for_work(lock, [&] { return queue.size() < queue_cap; });
                        if (queue.size() < queue_cap) {
                            const bool first = queue.empty();
                            queue.push_back(Item{result, plan.series, index});
                            lock.unlock();
                            if (first) pool.wake_receive();
                        } else {
                            lock.unlock();
                            ledger.finish(plan.series, index, AttemptOutcome::discarded);
                            ++stats.stale;
                        }
                    }
                    if (!tiles_published)
                        stats.tiles.fetch_add(completed_tiles(result), std::memory_order_relaxed);
                    stats.attempts.fetch_add(1, std::memory_order_relaxed);
                };
                for (std::uint32_t i = 0; i < count; ++i)
                    ledger.reserve_attempt(plan.series, plan.index + i, options.reserve_group);
                if (!options.scan_batch) {
                    if (profile) profile->begin(plan.index == 0);
                    // Both modes have a single issuer. An empty proofs pointer
                    // keeps verification synchronous while servicing preparation.
                    const auto result = (proofs || direct_gate_control)
                        ? coordinator.run_with_worker(ticket, plan.seed, plan.index, arithmetic, proof_timing,
                                                      options.defer_a_noise, allow_launch, proofs.get(),
                                                      [gate = options.gate] { if (gate) gate->service_control(); })
                        : coordinator.run_attempt(ticket, plan.seed, plan.index, arithmetic, proof_timing,
                                                  options.defer_a_noise, allow_launch);
                    if (profile) profile->mark(AttemptProfile::verified);
                    const bool early_drain = result.status == Status::found && options.gate &&
                                             compute && options.gate->reports_drains();
                    const auto control_error = proofs ? proofs->control_error() : nullptr;
                    // Close send admission before reclaim, checkpoint I/O or joining
                    // the verifier. A failed finish below escalates to immediate abort.
                    if (result.status == Status::error)
                        fail(result.error.empty() ? "attempt failed" : result.error, Failure::replies_only);
                    if (proofs && (result.status == Status::error || control_error)) {
                        // Never acknowledge a failed reclaim. Complete verification and
                        // the normal single settlement, including any pending replies.
                        try { options.gate->abort_proof(); } catch (...) {}
                        if (result.status != Status::error) {
                            try {
                                std::rethrow_exception(control_error);
                            } catch (const std::exception& error) {
                                deferred_error = std::string("proof control failed: ") + error.what();
                            } catch (...) {
                                deferred_error = "proof control failed";
                            }
                            stop.store(true);
                        }
                    } else if (options.gate && result.status != Status::error) {
                        if (early_drain) {
                            // Publish verified work before ACK. Keep the attempt cap
                            // and submit behind ledger.finish.
                            stats.tiles.fetch_add(completed_tiles(result), std::memory_order_relaxed);
                        }
                        const char* failure = early_drain ? "hit control failed" : "control confirmation failed";
                        try {
                            options.gate->confirm_attempt(early_drain);
                        } catch (const std::exception& error) {
                            deferred_error = std::string(failure) + ": " + error.what();
                        } catch (...) {
                            deferred_error = failure;
                        }
                        // Stop new work, settle this attempt once and drain pending replies.
                        if (!deferred_error.empty()) stop.store(true);
                    }
                    finish(plan.index, result, early_drain && !control_error);
                    if (profile && (result.status == Status::miss || result.status == Status::found))
                        profile->record(result.status == Status::found);
                    continue;
                }
                // All slots are reserved. Publish each verified find before
                // replaying the next one so the network can submit in parallel.
                // A failed finish may have committed to disk. Propagate it
                // directly to fail() and never attempt a second transition.
                std::uint32_t delivered = 0;
                bool publishing = false;
                const auto ready = [&](const Result& result) {
                    publishing = true;
                    finish(plan.index + delivered, result);
                    ++delivered;
                    publishing = false;
                };
                std::uint64_t finished_stamp = 0;
                std::function<void()> pending;
                if (fullk::compact_panel(ticket.job->shape) && plan.index + count == pearl::max_attempts &&
                    (options.max_attempts <= 0 ||
                     stats.attempts.load(std::memory_order_relaxed) + count <
                         static_cast<std::uint64_t>(options.max_attempts))) {
                    pending = [&] {
                        if (stop.load() || !coordinator.current(ticket)) return;
                        ledger.extend_window(plan.series);
                        // The final row is already staged. Winners replay their
                        // exact prefix, even when the last attempt itself wins.
                        if (finished_stamp) pearl::reset_finished_signal(finished_stamp);
                    };
                }
                const auto scan = [&](std::uint32_t n, const NextPanel& next) {
                    if (!pending) return options.scan_batch(n, next, pending);
                    return options.scan_batch(n, [&]() {
                        const auto* panel = next();
                        if (panel && panel->signal_attempt == pearl::max_attempts - 1)
                            finished_stamp = panel->signal_stamp;
                        return panel;
                    }, pending);
                };
                std::vector<Result> results;
                try {
                    results = coordinator.run_batch(ticket, plan.seed, plan.index, count,
                                                    scan, compute, allow_launch, ready);
                    if (results.size() != count) deferred_error = "invalid batch result count";
                } catch (const std::exception& error) {
                    if (publishing) throw;
                    deferred_error = std::string("batch execution failed: ") + error.what();
                } catch (...) {
                    if (publishing) throw;
                    deferred_error = "unknown batch execution failure";
                }
                if (!deferred_error.empty()) {
                    for (std::uint32_t i = delivered; i < count; ++i)
                        ledger.finish(plan.series, plan.index + i, AttemptOutcome::error);
                    stop.store(true);
                    break;
                }
                for (std::uint32_t i = delivered; i < count; ++i) {
                    const auto& result = results[i];
                    finish(plan.index + i, result);
                    if (result.status == Status::error && deferred_error.empty())
                        deferred_error = result.error.empty() ? "batch attempt failed" : result.error;
                }
                // Finish every reserved slot and drain any successful peers of
                // the failed slot before publishing a fatal arithmetic error.
                if (!deferred_error.empty()) stop.store(true);
            }
        } catch (const std::exception& error) {
            fail(error.what());
        } catch (...) {
            fail("compute stopped");
        }
        compute_done.store(true, std::memory_order_release);
        work_cv.notify_all();
    });

    std::thread network_thread([&] {
        bool connected = false;
        bool gzip = false;
        bool have_job = false;
        std::uint64_t epoch = 0;
        int next_request = 2;
        const int initial_backoff = std::max(1, options.reconnect_min_ms);
        int backoff = initial_backoff;
        std::optional<double> confirmed;
        std::vector<Pending> pending;
        constexpr std::size_t max_pending = 32;
        auto first_job_deadline = Clock::time_point::max();
        const auto started = Clock::now();
        const auto measured_hs = [&]() -> std::uint64_t {
            const double seconds = std::chrono::duration<double>(Clock::now() - started).count();
            if (seconds < 1 || !options.defer_a_noise) return 0;
            return static_cast<std::uint64_t>(stats.tiles.load() * double(fullk::inner)
                * fullk::hash_rows * fullk::hash_cols / seconds);
        };

        const auto publish_job = [&](const wire::Message& message) {
            Job job = message.job;
            job.connection = epoch;
            job.gzip = gzip;
            job.shape = options.shape;
            const auto ticket = coordinator.publish(job);
            {
                std::lock_guard<std::mutex> lock(work_mu);
                if (live.have && live.generation == ticket.generation) {
                    ++stats.duplicates;
                    return;
                }
                live = {true, ticket.generation, ticket};
            }
            have_job = true;
            backoff = initial_backoff;
            ++stats.jobs;
            {
                std::lock_guard<std::mutex> text(stats.text_mu);
                stats.job_id = job.job_id;
                stats.difficulty = confirmed.value_or(0.);
                // Kryptex PRL reports pdiff. This is display-only, from the
                // actual 256-bit target. Never alter the bound used by proof.
                if (kryptex_host(options.pool_host)) {
                    double target = 0.;
                    for (auto byte : job.target) target = target * 256. + byte;
                    stats.difficulty = std::ldexp(1., 224) / (target + 1.);
                }
                if (!stats.fatal.load()) {
                    stats.phase = "счёт";
                    stats.last_error.clear();
                }
            }
            work_cv.notify_all();
        };
        const auto disconnect = [&] {
            {
                std::lock_guard<std::mutex> lock(work_mu);
                live = {};
            }
            {
                std::lock_guard<std::mutex> text(stats.text_mu);
                stats.job_id.clear();
                stats.difficulty = 0;
            }
            work_cv.notify_all();
            pool.close();
            if (!connected) return;
            connected = false;
            coordinator.disconnect(epoch);
            stats.unknown.fetch_add(pending.size(), std::memory_order_relaxed);
            pending.clear();
            ledger.lose_connection(epoch);
        };
        const auto read_timeout = [&](Clock::time_point deadline) {
            const auto remain = std::chrono::ceil<Milliseconds>(deadline - Clock::now()).count();
            return static_cast<int>(std::clamp<Milliseconds::rep>(remain, 1, std::max(1, options.recv_timeout_ms)));
        };
        const auto check_ack_deadline = [&] {
            if (!pending.empty() && Clock::now() >= pending.front().deadline)
                throw std::runtime_error("share ACK timed out");
        };
        const auto receive = [&](const std::string& line) {
            // A read started on time can finish late, even for a zero-time poll.
            check_ack_deadline();
            if (failure.load() == Failure::abort) return;
            auto message = wire::parse_message(line, confirmed);
            if (message.kind == wire::MessageKind::difficulty) {
                if (message.difficulty > 0) confirmed = message.difficulty;
            } else if (message.kind == wire::MessageKind::notify) {
                if (failure.load() == Failure::none) publish_job(message);
            } else if (message.kind == wire::MessageKind::response) {
                const auto found = std::find_if(pending.begin(), pending.end(), [&](const Pending& entry) {
                    return entry.request == message.response.id;
                });
                if (found == pending.end()) {
                    ++stats.unmatched_responses;
                } else {
                    persist([&] { ledger.response(found->series, found->index, epoch, found->request,
                                                  message.response.accepted); });
                    if (message.response.accepted) ++stats.accepted;
                    else ++stats.rejected;
                    pending.erase(found);
                }
            }
        };
        std::size_t ready_reads = 0;
        try {
            pending.reserve(max_pending);
            auto drain_until = Clock::time_point::max();
            for (;;) {
                const auto mode = failure.load();
                if (mode == Failure::abort) break;
                if (mode == Failure::replies_only) {
                    if (!connected || pending.empty()) break;
                } else if (compute_done.load(std::memory_order_acquire)) {
                    std::lock_guard<std::mutex> lock(work_mu);
                    if (stop.load() && (!connected || (queue.empty() && pending.empty()))) break;
                    // A capped worker can finish without a console setting stop.
                    // Give its last submissions and late ACKs the same bounded
                    // drain window, then persist unresolved intents as uncertain.
                    if (drain_until == Clock::time_point::max())
                        drain_until = Clock::now() + Milliseconds(1500);
                    if (Clock::now() >= drain_until) break;
                }
                try {
                    if (!connected) {
                        if (stop.load()) break;
                        set_phase(stats, "подключение");
                        epoch = persist([&] { return ledger.next_connection(); });
                        pool.connect();
                        connected = true;
                        ready_reads = 0;
                        confirmed.reset();
                        have_job = gzip = false;
                        next_request = 2;
                        ++stats.connections;
                        set_phase(stats, "авторизация");
                        pool.send_line(authorize_line(1, options));
                        const auto deadline = Clock::now() + Milliseconds(options.authorize_timeout_ms);
                        std::optional<wire::Message> early;
                        while (!stop.load()) {
                            if (Clock::now() >= deadline)
                                throw std::runtime_error("authorize timed out");
                            auto line = pool.recv_line(read_timeout(deadline));
                            if (!line) continue;
                            auto message = wire::parse_message(*line, confirmed);
                            if (message.kind == wire::MessageKind::response && message.response.id == 1) {
                                if (!message.response.accepted)
                                    throw std::runtime_error("authorize rejected");
                                gzip = message.response.gzip;
                                break;
                            }
                            if (message.kind == wire::MessageKind::difficulty && message.difficulty > 0)
                                confirmed = message.difficulty;
                            else if (message.kind == wire::MessageKind::notify)
                                early = std::move(message); // Only the latest job can still be current.
                        }
                        if (stop.load()) break;
                        set_phase(stats, "ожидание работы");
                        first_job_deadline = Clock::now() + Milliseconds(options.first_job_timeout_ms);
                        if (early) publish_job(*early);
                    }
                    if (!have_job && Clock::now() >= first_job_deadline)
                        throw std::runtime_error("first job timed out");
                    check_ack_deadline();

                    // Keep the front item visible to the series barrier until
                    // commit has completed. No socket I/O under either mutex.
                    bool can_submit = false;
                    Item item;
                    {
                        std::lock_guard<std::mutex> lock(work_mu);
                        if (failure.load() == Failure::none && !queue.empty() && pending.size() < max_pending) {
                            item = queue.front();
                            can_submit = true;
                        }
                    }
                    // An ACK and its replacement job can share the input buffer.
                    // Give that burst priority over the next queued proof. Check
                    // deadlines between frames and bound reads under continuous
                    // traffic to one full ACK window plus a notification.
                    if (!can_submit) {
                        ready_reads = 0;
                        int timeout = std::max(1, options.recv_timeout_ms);
                        if (!have_job) timeout = read_timeout(first_job_deadline);
                        if (!pending.empty()) timeout = std::min(timeout, read_timeout(pending.front().deadline));
                        if (auto line = pool.recv_line(timeout)) receive(*line);
                        continue;
                    }
                    if (ready_reads < max_pending + 1) {
                        if (auto line = pool.recv_line(0)) {
                            ++ready_reads;
                            receive(*line);
                            continue;
                        }
                    }
                    ready_reads = 0;
                    if (failure.load() != Failure::none) continue;
                    check_ack_deadline();
                    if (next_request == std::numeric_limits<int>::max())
                        throw std::runtime_error("new connection required for request id rollover");
                    const int request = next_request++;
                    std::string payload;
                    const bool committed = coordinator.commit(item.result, [&](const Share& share) {
                        if (!share.ticket.job || share.ticket.job->connection != epoch) return false;
                        payload = submit_line(request, share, gzip, measured_hs());
                        if (failure.load() != Failure::none) return false;
                        persist([&] { ledger.intent(item.series, item.index, epoch, request); });
                        return true;
                    });
                    {
                        std::lock_guard<std::mutex> lock(work_mu);
                        queue.pop_front();
                    }
                    work_cv.notify_all();
                    if (committed) {
                        // Final send admission is ordered against fail() after
                        // the durable write. Never replay a stranded intent.
                        if (failure.load() != Failure::none) {
                            ++stats.unknown;
                            persist([&] { ledger.uncertain(item.series, item.index); });
                            continue;
                        }
                        // Even a throwing send can have delivered part or all
                        // of the frame. Disconnect accounts for it exactly once.
                        pending.push_back({request, item.series, item.index,
                                           Clock::now() + Milliseconds(options.ack_timeout_ms)});
                        pool.send_line(payload);
                        ++stats.submits;
                    } else {
                        persist([&] { ledger.finish(item.series, item.index, AttemptOutcome::discarded); });
                        ++stats.stale;
                    }
                } catch (const LedgerFailure&) {
                    throw;
                } catch (const std::exception& error) {
                    note_error(stats, options, error.what());
                    disconnect();
                    if (stop.load()) break;
                    set_phase(stats, "переподключение");
                    stats.retry_ms.store(backoff);
                    sleep_ms(backoff, stop);
                    stats.retry_ms.store(0);
                    backoff = backoff > options.reconnect_max_ms / 2 ? options.reconnect_max_ms : backoff * 2;
                }
            }
        } catch (const std::exception& error) {
            fail(error.what());
        } catch (...) {
            fail("network stopped");
        }
        try {
            disconnect();
        } catch (const std::exception& error) {
            fail(error.what());
        }
        work_cv.notify_all();
    });

    compute_thread.join();
    network_thread.join();
    // A disconnect during shutdown can leave unsent finds in the queue.
    // If persistence itself failed, let the next verified reopen recover.
    if (!stats.fatal.load()) {
        try {
            for (const auto& item : queue) {
                ledger.finish(item.series, item.index, AttemptOutcome::discarded);
                ++stats.stale;
            }
            // A late claim may have pre-covered a fresh series after the
            // network thread disconnected. Now there are no writers left.
            ledger.lose_connection(ledger.connection());
        } catch (const std::exception& error) {
            fail(error.what());
        }
    }
    if (!deferred_error.empty()) fail(deferred_error);
    set_phase(stats, stats.fatal.load() ? "ошибка" : "остановка");
}

} // namespace neuro::host
