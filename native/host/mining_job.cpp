// SPDX-License-Identifier: MIT
#include "neuro/mining_job.hpp"
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
#include "neuro/inference_gate.hpp"
#endif
#include "proof_worker.hpp"
#include "neuro/compute_suspend.hpp"
#include "neuro/selected_tile.hpp"

#include <cp_noise.h>

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <utility>

namespace neuro::host {
namespace {

bool same_job(const Job& left, const Job& right) {
    return left.job_id == right.job_id && left.header == right.header &&
           left.target == right.target && left.cert_version == right.cert_version &&
           left.shape.rows == right.shape.rows && left.shape.cols == right.shape.cols &&
           left.gzip == right.gzip && left.connection == right.connection;
}

bool same_ticket(const Ticket& left, const Ticket& right) {
    return left.generation == right.generation && left.job == right.job && left.attempt == right.attempt;
}

struct ScopeExit {
    std::function<void()> finish;
    ~ScopeExit() { finish(); }
};

void validate(const Job& job) {
    if (job.job_id.empty() || job.job_id.size() > 127 ||
        job.job_id.find('\0') != std::string::npos)
        throw std::invalid_argument("job_id must contain 1..127 non-NUL bytes");
    if (!job.connection)
        throw std::invalid_argument("connection identity must be nonzero");
    if (job.cert_version != 2 && job.cert_version != 3)
        throw std::invalid_argument("only certificate versions 2 and 3 are supported");
    if (!fullk::valid_panel(job.shape))
        throw std::invalid_argument("unsupported job dimensions");
    (void)proof::scaled_target(job.target);
}

fullk::Input extract_panel(const fullk::Input& input, proof::Tile tile) {
    const int first_row = tile.row / 16 * 16;
    const auto a_first = input.a.begin() + static_cast<std::size_t>(first_row) * fullk::inner;
    const auto b_first = input.bt.begin() + static_cast<std::size_t>(tile.col) * fullk::inner;
    const auto panel_bytes = static_cast<std::size_t>(16) * fullk::inner;
    return fullk::Input{{16, 16}, {a_first, a_first + panel_bytes},
                             {b_first, b_first + panel_bytes}};
}

// The CPU check uses local panel rows. Dense candidate words still use
// the original grid, while a winner-only result already has one tile.
void check_selected_tile(const fullk::Input& panel, fullk::Shape shape,
                         const fullk::Result& candidate, proof::Tile tile) {
    const int half = (tile.row % 16) / fullk::hash_rows;
    const auto expected = fullk::selected_tile(panel, half);
    const auto tiles = fullk::tile_count(shape);
    const auto spatial = static_cast<std::size_t>(tile.row / fullk::hash_rows) *
                         (shape.cols / fullk::hash_cols) + tile.col / fullk::hash_cols;
    for (int milestone = 0; milestone < fullk::milestones; ++milestone) {
        const auto observed = candidate.winner ? candidate.winner->words[milestone]
            : candidate.transcript[static_cast<std::size_t>(milestone) * tiles + spatial];
        if (observed != expected[milestone])
            throw std::runtime_error("selected-tile transcript differs from independent CPU reference");
    }
}

} // namespace

const char* status_name(Status status) noexcept {
    switch (status) {
    case Status::found: return "found";
    case Status::miss: return "miss";
    case Status::cancelled: return "cancelled";
    case Status::error: return "error";
    }
    return "error";
}

Ticket Coordinator::publish(Job job) {
    validate(job);
    auto immutable = std::make_shared<const Job>(std::move(job));
    std::lock_guard<std::mutex> lock(mutex_);
    if (job_ && same_job(*job_, *immutable)) return {generation_, job_};
    advance_locked();
    job_ = std::move(immutable);
    committed_ = 0;
    root_seed_.reset();
    next_attempt_ = 0;
    running_ = false;
    return {generation_, job_};
}

void Coordinator::restore_progress(const Ticket& ticket, const Seed& root_seed,
                                   std::uint32_t next_attempt) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!current_locked(ticket) || ticket.attempt)
        throw std::invalid_argument("recovery requires a current unbound job ticket");
    if (root_seed_ || next_attempt_ || running_ || committed_)
        throw std::invalid_argument("progress can only be restored into a fresh generation");
    if (next_attempt > pearl::max_attempts)
        throw std::invalid_argument("recovered attempt prefix exceeds 64");
    root_seed_ = root_seed;
    next_attempt_ = next_attempt;
    committed_ = next_attempt == 64 ? std::numeric_limits<std::uint64_t>::max() :
                 ((std::uint64_t{1} << next_attempt) - 1);
}

void Coordinator::advance_locked() {
    if (generation_ == std::numeric_limits<std::uint64_t>::max())
        throw std::overflow_error("job generation exhausted");
    ++generation_;
}

bool Coordinator::series_complete(const Ticket& ticket) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return current_locked(ticket) && !ticket.attempt && !running_ &&
           next_attempt_ == pearl::max_attempts;
}

void Coordinator::open_series(const Ticket& ticket) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!current_locked(ticket) || ticket.attempt)
        throw std::invalid_argument("a series requires a current unbound job ticket");
    if (running_) throw std::invalid_argument("an attempt is still running");
    if (next_attempt_ != pearl::max_attempts)
        throw std::invalid_argument("a series opens only after attempts 0..63");
    root_seed_.reset();
    next_attempt_ = 0;
    committed_ = 0;
}

void Coordinator::invalidate() {
    std::lock_guard<std::mutex> lock(mutex_);
    advance_locked();
    job_.reset();
    committed_ = 0;
    root_seed_.reset();
    next_attempt_ = 0;
    running_ = false;
}

bool Coordinator::disconnect(std::uint64_t connection) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!job_ || job_->connection != connection) return false;
    advance_locked();
    job_.reset();
    committed_ = 0;
    root_seed_.reset();
    next_attempt_ = 0;
    running_ = false;
    return true;
}

bool Coordinator::current_locked(const Ticket& ticket) const {
    return job_ && ticket.job == job_ && ticket.generation == generation_;
}

bool Coordinator::current(const Ticket& ticket) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return current_locked(ticket);
}

Result Coordinator::run_one(const Ticket& ticket, const Seed& seed, const Compute& compute,
                            const Checkpoint& checkpoint) {
    return run_attempt(ticket, seed, 0, compute, checkpoint);
}

bool Coordinator::claim_locked(const Ticket& ticket, const Seed& seed, std::uint32_t index,
                               std::uint32_t count) {
    if (!current_locked(ticket)) return false;
    if (ticket.attempt) throw std::invalid_argument("run_attempt requires an unbound job ticket");
    if (index >= pearl::max_attempts || count < 1 || count > pearl::max_attempts - index)
        throw std::invalid_argument("attempt index exceeds 63");
    if (running_) throw std::invalid_argument("an attempt is already running for this generation");
    if (index != next_attempt_) throw std::invalid_argument("attempt indices must be consecutive and single-use");
    if (root_seed_ && *root_seed_ != seed)
        throw std::invalid_argument("root seed differs from the pinned generation plan");
    root_seed_ = seed;
    next_attempt_ += count;
    running_ = true;
    return true;
}

Result Coordinator::run_attempt(const Ticket& job_ticket, const Seed& seed, std::uint32_t index,
                                const Compute& compute, const Checkpoint& checkpoint,
                                bool defer_a_noise, const std::function<bool()>& allow_launch) {
    return run_with_worker(job_ticket, seed, index, compute, checkpoint, defer_a_noise, allow_launch, nullptr);
}

Result Coordinator::run_with_worker(const Ticket& job_ticket, const Seed& seed, std::uint32_t index,
                                    const Compute& compute, const Checkpoint& checkpoint,
                                    bool defer_a_noise, const std::function<bool()>& allow_launch,
                                    ProofWorker* worker, const std::function<void()>& prepare_control) {
    if (!allow_launch) await_compute_slot();
    Ticket ticket = job_ticket;
    bool claimed = false;
    ScopeExit release{[&] {
        if (claimed) {
            std::lock_guard<std::mutex> lock(mutex_);
            if (current_locked(ticket)) running_ = false;
        }
    }};
    try {
        std::lock_guard<std::mutex> lock(mutex_);
        claimed = claim_locked(ticket, seed, index, 1);
    } catch (const std::exception& error) {
        Result result;
        result.ticket = ticket;
        result.error = error.what();
        return result;
    }
    if (!claimed) {
        Result result;
        result.ticket = ticket;
        result.status = Status::cancelled;
        return result;
    }
    ticket.attempt = std::make_shared<const AttemptIdentity>(AttemptIdentity{seed, index});
    return evaluate_claimed(ticket, compute, checkpoint, defer_a_noise, allow_launch, worker, prepare_control);
}

namespace {

pearl::Request request_for(const Ticket& ticket, bool defer_a_noise) {
    pearl::Request request;
    request.shape = ticket.job->shape;
    request.header.assign(ticket.job->header.begin(), ticket.job->header.end());
    request.seed.assign(ticket.attempt->root_seed.begin(), ticket.attempt->root_seed.end());
    request.cert_version = ticket.job->cert_version;
    request.attempt_index = ticket.attempt->index;
    request.defer_a_noise = defer_a_noise;
    request.narrow_deferred = defer_a_noise;
    return request;
}

fullk::Input panel_for(const Ticket& ticket, pearl::PreparedInput& prepared) {
    fullk::Input input = prepared.noisy;
    input.device_fuse_a = true;
    input.device_jackpot = true;
    input.jackpot_bound = proof::scaled_target(ticket.job->target);
    input.signal_a.swap(prepared.signal_a);
    input.a_noise_seed = prepared.a_noise_seed;
    std::copy(PEARL_SEED_LABEL_A, PEARL_SEED_LABEL_A + 32, input.a_noise_label.begin());
    input.signal_stamp = prepared.signal_stamp;
    input.signal_attempt = ticket.attempt->index;
    input.changed_row = prepared.changed_row;
    if (fullk::compact_panel(input.shape)) input.signal_rows = prepared.mutation_rows;
    return input;
}

} // namespace

std::vector<Result> Coordinator::run_batch(const Ticket& ticket, const Seed& seed, std::uint32_t first,
                                           std::uint32_t count, const ScanBatch& scan, const Compute& compute,
                                           const std::function<bool()>& allow_launch,
                                           const std::function<void(const Result&)>& ready) {
    if (!count || count > batch_limit) throw std::invalid_argument("invalid scan batch size");
    std::vector<Result> results(count);
    for (auto& result : results) {
        result.ticket = ticket;
        result.status = Status::cancelled;
    }
    bool claimed = false;
    ScopeExit release{[&] {
        if (claimed) {
            std::lock_guard<std::mutex> lock(mutex_);
            if (current_locked(ticket)) running_ = false;
        }
    }};
    std::vector<fullk::Input> panels;
    std::vector<int> hits;
    int tiles = 0;
    try {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            claimed = claim_locked(ticket, seed, first, count);
            if (!claimed) return results;
        }
        if (!scan || !compute || !allow_launch) throw std::invalid_argument("incomplete batch backend");
        for (std::uint32_t i = 0; i < count; ++i)
            results[i].ticket.attempt = std::make_shared<const AttemptIdentity>(AttemptIdentity{seed, first + i});

        panels.reserve(count);
        {
            ComputeLease admission(true);
            if (!admission || !allow_launch() || !current(ticket)) return results;
            bool interrupted = false;
            const auto permitted = [&] {
                return !compute_suspended() && allow_launch() && current(ticket);
            };
            // Submit each row (including a cold full reload) before
            // preparing another one moves the process cache.
            hits = scan(count, [&]() -> const fullk::Input* {
                if (panels.size() >= count || interrupted)
                    throw std::runtime_error("batch backend requested extra work");
                if (!permitted()) { interrupted = true; return nullptr; }
                const auto& bound = results[panels.size()].ticket;
                auto prepared = pearl::prepare_zero_b(request_for(bound, true));
                if (!permitted()) { interrupted = true; return nullptr; }
                panels.push_back(panel_for(bound, prepared));
                return &panels.back();
            });
            if (hits.size() != panels.size() || (!interrupted && hits.size() != count))
                throw std::runtime_error("incomplete batch result");
        }

        tiles = static_cast<int>(fullk::tile_count(ticket.job->shape));
        for (const int hit : hits)
            if (hit < -1 || hit >= tiles) throw std::runtime_error("batch tile outside grid");
    } catch (const std::exception& error) {
        // Device errors remain fatal even if a newer generation arrived.
        results[0].status = Status::error;
        results[0].error = error.what();
        return results;
    } catch (...) {
        results[0].status = Status::error;
        results[0].error = "unknown batch exception";
        return results;
    }
    for (std::size_t i = 0; i < hits.size() && current(ticket); ++i) {
        auto& result = results[i];
        if (hits[i] < 0) {
            result.status = Status::miss;
            result.tiles_scanned = tiles;
        } else {
            // Only replay winners. prepare_zero_b reconstructs the exact
            // prefix on a rewind. Check both the reconstructed identity
            // and the winning tile against the scan before verifying it.
            const auto replay = [&](const fullk::Input& input) {
                if (input.a_noise_seed != panels[i].a_noise_seed ||
                    input.bt_resident_stamp != panels[i].bt_resident_stamp ||
                    input.signal_attempt != panels[i].signal_attempt ||
                    input.signal_rows != panels[i].signal_rows ||
                    input.jackpot_bound != panels[i].jackpot_bound)
                    throw std::runtime_error("batch panel changed during replay");
                auto arithmetic = compute(input);
                const int columns = ticket.job->shape.cols / fullk::hash_cols;
                if (!arithmetic.jackpot_evaluated || !arithmetic.jackpot_hit ||
                    arithmetic.jackpot_row != (hits[i] / columns) * fullk::hash_rows ||
                    arithmetic.jackpot_col != (hits[i] % columns) * fullk::hash_cols)
                    throw std::runtime_error("batch winner changed during replay");
                return arithmetic;
            };
            result = evaluate_claimed(result.ticket, replay, {}, true, allow_launch);
            if (result.status == Status::error) break;
        }
        // The entire scan was validated before the first publication.
        // Sink exceptions must not turn a published slot into a scan error.
        if (ready) ready(result);
    }
    return results;
}

Result Coordinator::evaluate_claimed(const Ticket& ticket, const Compute& compute, const Checkpoint& checkpoint,
                                     bool defer_a_noise, const std::function<bool()>& allow_launch,
                                     ProofWorker* worker, const std::function<void()>& prepare_control) {
    Result result;
    result.ticket = ticket;
    bool checking_hit = false;
    bool control_failed = false;
    const auto stale = [&] {
        if (current(ticket)) return false;
        result.status = Status::cancelled;
        result.error.clear();
        return true;
    };
    const auto step = [&](Stage stage) {
        if (stale()) return false;
        if (checkpoint) checkpoint(stage, ticket);
        return !stale();
    };
    try {
        if (!step(Stage::before_prepare)) return result;
        if (!compute) throw std::invalid_argument("missing arithmetic backend");
        const auto request = request_for(ticket, defer_a_noise);
        // Job replacement may cancel preparation, but it must not hide a
        // failed reclaim or control acknowledgement from the issuer.
        auto prepared = !prepare_control ? pearl::prepare_zero_b(request)
            : pearl::prepare_zero_b(request, [&] {
                try { prepare_control(); }
                catch (...) { control_failed = true; throw; }
            });
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
        if (!step(Stage::after_prepare)) return result;
        fullk::Input arithmetic_input = defer_a_noise ? panel_for(ticket, prepared) : prepared.noisy;
        // Report CPU readiness after constructing the arithmetic input but
        // before taking ComputeLease. Device admission is still mandatory.
        if (!step(Stage::before_compute)) return result;
#else
        if (!step(Stage::after_prepare) || !step(Stage::before_compute)) return result;
        fullk::Input arithmetic_input = defer_a_noise ? panel_for(ticket, prepared) : prepared.noisy;
#endif
        // CPU preparation can span a change in the inference budget. Cancel
        // the reserved index without submitting work on a newly busy GPU.
        std::optional<ComputeLease> admission;
        if (allow_launch) {
            admission.emplace(true);
            // A replacement job cannot clear a control failure such as a lost drain ACK.
            bool admitted;
            try {
                admitted = *admission && allow_launch();
            } catch (const std::exception& error) {
                result.status = Status::error;
                result.error = std::string("launch admission failed: ") + error.what();
                return result;
            } catch (...) {
                result.status = Status::error;
                result.error = "launch admission failed: non-standard exception";
                return result;
            }
            if (!admitted || !current(ticket)) {
                result.status = Status::cancelled;
                return result;
            }
        }
        fullk::Result arithmetic;
        try {
            arithmetic = compute(arithmetic_input);
            admission.reset();
            if (defer_a_noise) prepared.signal_a.swap(arithmetic_input.signal_a);
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
        } catch (const PulseCancelled&) {
            // Gate revoked immediately before callback entry. No GPU submission.
            result.status = Status::cancelled;
            return result;
#endif
        } catch (const std::exception& error) {
            // Compute is not preempted by ticket invalidation. In particular,
            // a concurrent new job must not hide a failed CUDA context behind
            // an ordinary cancelled result and permit reuse of that worker.
            result.status = Status::error;
            result.error = std::string("arithmetic backend failed: ") + error.what();
            return result;
        } catch (...) {
            result.status = Status::error;
            result.error = "arithmetic backend failed: non-standard exception";
            return result;
        }
        if (!step(Stage::after_compute)) return result;
        const auto buffers_match = [&] {
            return arithmetic.transcript.size() == fullk::transcript_words(request.shape) &&
                   (arithmetic.final_c.empty() ||
                    arithmetic.final_c.size() ==
                        static_cast<std::size_t>(request.shape.rows) * request.shape.cols);
        };
        proof::Tile tile{-1, -1};
        pearl::Digest hash{};
        if (arithmetic.winner && (!defer_a_noise || !arithmetic.jackpot_evaluated || !arithmetic.jackpot_hit))
            throw std::runtime_error("unexpected winning transcript from backend");
        if (arithmetic.jackpot_evaluated && !arithmetic.jackpot_hit) {
            if (stale()) return result;
            result.tiles_scanned = fullk::tile_count(request.shape);
            result.status = Status::miss;
            return result;
        }
        // evaluate_tile checks the explicit winner against the grid and
        // rejects any mixed dense/selected buffers before the CPU oracle.
        if (!arithmetic.winner && !buffers_match())
            throw std::runtime_error("backend returned an invalid arithmetic buffer size");
        if (arithmetic.jackpot_evaluated) {
            tile = {arithmetic.jackpot_row, arithmetic.jackpot_col};
            const auto jackpot = proof::evaluate_tile(prepared, arithmetic, tile, ticket.job->target);
            if (!jackpot.meets_target)
                throw std::runtime_error("device jackpot tile does not meet the target");
            hash = jackpot.hash;
            result.tiles_scanned = std::size_t(tile.row / fullk::hash_rows) *
                                       std::size_t(request.shape.cols / fullk::hash_cols) +
                                   std::size_t(tile.col / fullk::hash_cols) + 1;
        } else {
            for (int row = 0; row < request.shape.rows && tile.row < 0; row += fullk::hash_rows) {
                for (int col = 0; col < request.shape.cols; col += fullk::hash_cols) {
                    if (stale()) return result;
                    const auto jackpot = proof::evaluate_tile(prepared, arithmetic, {row, col},
                                                               ticket.job->target);
                    ++result.tiles_scanned;
                    if (jackpot.meets_target) {
                        tile = {row, col};
                        hash = jackpot.hash;
                        break;
                    }
                }
            }
        }
        if (tile.row < 0) {
            if (!stale()) result.status = Status::miss;
            return result;
        }
        // A replacement may cancel work at a checkpoint. Once checking a
        // hit, a failure must survive that cancellation and prevent an ACK.
        checking_hit = true;
        // The worker exclusively borrows this attempt's prepared input until
        // call returns. Deferred materialization can fill signal_a under the
        // donor lock. Only the issuer services the gate during this interval.
        const auto make_panel = [&prepared, tile, defer_a_noise] {
            return defer_a_noise
                ? pearl::materialize_proof_panel(prepared, tile.row, tile.col)
                : extract_panel(prepared.noisy, tile);
        };
        const auto panel = worker ? worker->call(make_panel) : make_panel();
        if (!step(Stage::before_proof)) return result;
        check_selected_tile(panel, request.shape, arithmetic, tile);
        if (stale()) return result;
        // The narrow input has already been materialized and independently
        // checked. Build and verify need neither the process cache nor the gate.
        const auto build = [&request, &input = std::as_const(prepared), tile, defer_a_noise] {
            return defer_a_noise ? proof::build_deferred_plain(request, input, tile)
                                 : proof::build_plain(request, input, tile);
        };
        auto raw_proof = worker ? worker->call(build) : build();
        if (!step(Stage::after_proof)) return result;
        const auto verify = [&header = request.header, &bytes = std::as_const(raw_proof),
                             job = ticket.job, version = request.cert_version] {
            return proof::verify_plain(header, bytes, job->target, version);
        };
        const auto verification = worker ? worker->call(verify) : verify();
        const bool still_current = step(Stage::after_verify);
        if (!verification.valid)
            throw std::runtime_error("real proof verification failed: " + verification.error);
        if (!still_current) return result;
        result.share = std::make_shared<const Share>(Share{ticket, tile, hash, std::move(raw_proof)});
        result.verified_share_ = result.share;
        result.status = Status::found;
    } catch (const std::exception& error) {
        if (checking_hit || control_failed || !stale()) {
            result.status = Status::error;
            result.error = error.what();
        }
    } catch (...) {
        if (checking_hit || control_failed || !stale()) {
            result.status = Status::error;
            result.error = control_failed ? "preparation control failed: non-standard exception"
                                          : "unknown backend or checkpoint exception";
        }
    }
    return result;
}

bool Coordinator::commit(const Result& result, const Sink& sink) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (result.status != Status::found || !result.share ||
        result.share != result.verified_share_ ||
        !same_ticket(result.ticket, result.share->ticket) ||
        !current_locked(result.ticket) || !result.ticket.attempt ||
        result.ticket.attempt->index >= pearl::max_attempts || !root_seed_ ||
        result.ticket.attempt->root_seed != *root_seed_ || !sink)
        return false;
    const auto mask = std::uint64_t{1} << result.ticket.attempt->index;
    if (committed_ & mask) return false;
    committed_ |= mask;
    return sink(*result.share);
}

} // namespace neuro::host
