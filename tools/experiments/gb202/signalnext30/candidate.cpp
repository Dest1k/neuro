// SPDX-License-Identifier: MIT
// Isolated read-only seed preview and independent next-series signal slot.
#include "neuro/miner_ledger.hpp"
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>
#include <unistd.h>

namespace {
namespace fs = std::filesystem;
using neuro::host::AttemptOutcome;
using neuro::host::Job;
using neuro::host::MinerLedger;
using neuro::host::Seed;
using neuro::pearl::Digest;
using neuro::pearl::PreparedInput;
using neuro::pearl::Request;
using neuro::fullk::compact_panel;

std::size_t checks = 0;
void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

struct Slot {
    Slot() = default;
    Slot(const Slot&) = delete;
    Slot& operator=(const Slot&) = delete;
    Digest job_key{};
    Digest seed{};
    Digest commitment_a{};
    Digest commitment_b{};
    Digest a_noise_seed{};
    Digest b_noise_seed{};
    Digest row_seed{};
    neuro::fullk::Shape shape{};
    int cert_version = 3;
    std::uint32_t attempt = 0;
    int changed_row = -1;
    std::vector<int> mutation_rows;
    std::vector<std::int8_t> signal;
    std::shared_ptr<const std::vector<std::int8_t>> bt_snapshot;
    std::uint64_t bt_stamp = 0;
    PearlMatrixHash* hash = nullptr;
    ~Slot() { pearl_matrix_hash_free(hash); }
};

Request make_request(const Job& job, const Seed& seed, std::uint32_t index) {
    Request request;
    request.shape = job.shape;
    request.header.assign(job.header.begin(), job.header.end());
    request.seed.assign(seed.begin(), seed.end());
    request.cert_version = job.cert_version;
    request.attempt_index = index;
    request.defer_a_noise = request.narrow_deferred = true;
    return request;
}

void validate_request(const Request& request) {
    if (!neuro::fullk::valid_panel(request.shape) || !compact_panel(request.shape) ||
        request.header.size() != neuro::pearl::header_bytes ||
        request.seed.size() != neuro::pearl::attempt_seed_bytes ||
        (request.cert_version != 2 && request.cert_version != 3) ||
        !request.defer_a_noise || !request.narrow_deferred)
        throw std::invalid_argument("unsupported next-series request");
}

void set_donor_config() {
    pearl_set_cutlass_fused(0);
    pearl_set_contiguous_tiles(1);
    pearl_set_contiguous_tile_shape(neuro::fullk::hash_rows, neuro::fullk::hash_cols);
}

class NextSignal {
public:
    void prepare(std::uint64_t generation, const Request& request, const PreparedInput& previous) {
        if (pending_) {
            cancel();
            throw std::logic_error("an unclaimed next signal already exists");
        }
        validate_request(request);
        if (request.attempt_index != 0) throw std::invalid_argument("next signal requires index zero");
        auto slot = spare_ ? std::move(spare_) : std::make_unique<Slot>();
        const std::size_t a_size = static_cast<std::size_t>(request.shape.rows) * neuro::fullk::inner;
        set_donor_config();
        Digest job_key{};
        pearl_job_key(request.header.data(), neuro::pearl::header_bytes, job_key.data());
        if (job_key != previous.job_key || request.shape.rows != previous.noisy.shape.rows ||
            request.shape.cols != previous.noisy.shape.cols)
            throw std::invalid_argument("next signal job differs from the live generation");

        slot->job_key = job_key;
        std::copy(request.seed.begin(), request.seed.end(), slot->seed.begin());
        slot->shape = request.shape;
        slot->cert_version = request.cert_version;
        slot->attempt = 0;
        slot->mutation_rows.clear();
        slot->signal.assign(a_size, 0);
        if (slot->hash) pearl_matrix_hash_invalidate(slot->hash);
        slot->row_seed = neuro::pearl::derive_row_seed(request.seed, 0);
        if (pearl_fill_random_a_row(slot->row_seed.data(), neuro::pearl::attempt_seed_bytes,
                                    request.shape.rows, neuro::fullk::inner,
                                    slot->signal.data(), &slot->changed_row) != 0 ||
            slot->changed_row < 0 || slot->changed_row >= request.shape.rows)
            throw std::runtime_error("donor failed to prepare next signal row");
        slot->mutation_rows.push_back(slot->changed_row);
        if (!slot->hash) slot->hash = pearl_matrix_hash_create();
        if (!slot->hash || pearl_matrix_hash_digest(slot->hash, slot->signal.data(), slot->signal.size(),
                                                    slot->job_key.data(), nullptr, 0,
                                                    slot->commitment_a.data(), nullptr) != 0)
            throw std::runtime_error("donor failed to commit next signal");
        slot->commitment_b = previous.commitment_b;
        pearl_derive_noise_seeds(slot->job_key.data(), slot->commitment_a.data(), slot->commitment_b.data(),
                                 static_cast<std::uint32_t>(slot->shape.rows),
                                 static_cast<std::uint32_t>(slot->shape.cols), slot->cert_version == 3,
                                 slot->b_noise_seed.data(), slot->a_noise_seed.data());
        if (slot->b_noise_seed != previous.b_noise_seed)
            throw std::invalid_argument("next signal requires a different noisy Bt");
        slot->bt_stamp = previous.noisy.bt_resident_stamp;
        pending_ = std::move(slot);
        generation_ = generation;
    }

    std::unique_ptr<Slot> adopt(std::uint64_t generation, const Request& request,
                                const PreparedInput& previous, bool admitted) {
        if (!pending_) return nullptr;
        // Consume once, even if constructing the view throws.
        auto slot = std::move(pending_);
        bool match = admitted && generation_ == generation;
        if (match) {
            try { validate_request(request); }
            catch (const std::invalid_argument&) { match = false; }
        }
        if (match) {
            set_donor_config();
            Digest job_key{};
            pearl_job_key(request.header.data(), neuro::pearl::header_bytes, job_key.data());
            match = request.attempt_index == 0 && request.cert_version == slot->cert_version &&
                    request.seed.size() == slot->seed.size() &&
                    std::equal(request.seed.begin(), request.seed.end(), slot->seed.begin()) &&
                    request.shape.rows == slot->shape.rows && request.shape.cols == slot->shape.cols &&
                    job_key == slot->job_key && previous.job_key == slot->job_key &&
                    previous.noisy.shape.rows == slot->shape.rows &&
                    previous.noisy.shape.cols == slot->shape.cols &&
                    previous.commitment_b == slot->commitment_b &&
                    previous.b_noise_seed == slot->b_noise_seed &&
                    previous.noisy.bt_resident_stamp == slot->bt_stamp;
        }
        if (match) {
            // The caller can hold matching metadata after another job has
            // replaced Bt. Validate the live stamp and length under the
            // adapter mutex. Hold the returned view only while using the slot.
            try {
                const auto bytes = static_cast<std::size_t>(slot->shape.cols) * neuro::fullk::inner;
                slot->bt_snapshot = neuro::pearl::snapshot_cached_noisy_bt(slot->bt_stamp, bytes);
                return slot;
            } catch (const std::invalid_argument&) {
                // A stale generation is a miss. Never publish this forecast.
            }
        }
        recycle(std::move(slot));
        return nullptr;
    }

    void cancel() { recycle(std::move(pending_)); }
    bool pending() const { return static_cast<bool>(pending_); }
    const Slot* pending_address() const { return pending_.get(); }
    void recycle(std::unique_ptr<Slot> slot) {
        if (!slot) return;
        slot->bt_snapshot.reset();
        if (!spare_) spare_ = std::move(slot);
    }

private:
    std::unique_ptr<Slot> pending_;
    std::unique_ptr<Slot> spare_;
    std::uint64_t generation_ = 0;
};

void advance(Slot& slot, const Request& request) {
    validate_request(request);
    set_donor_config();
    Digest job_key{};
    pearl_job_key(request.header.data(), neuro::pearl::header_bytes, job_key.data());
    if (request.attempt_index != slot.attempt + 1 || request.attempt_index >= neuro::pearl::max_attempts ||
        request.shape.rows != slot.shape.rows || request.shape.cols != slot.shape.cols ||
        request.cert_version != slot.cert_version || request.seed.size() != slot.seed.size() ||
        !std::equal(request.seed.begin(), request.seed.end(), slot.seed.begin()) || job_key != slot.job_key)
        throw std::invalid_argument("signal advance differs from the adopted series");
    const auto row_seed = neuro::pearl::derive_row_seed(request.seed, request.attempt_index);
    if (pearl_fill_random_a_row(row_seed.data(), neuro::pearl::attempt_seed_bytes,
                                slot.shape.rows, neuro::fullk::inner,
                                slot.signal.data(), &slot.changed_row) != 0 ||
        slot.changed_row < 0 || slot.changed_row >= slot.shape.rows)
        throw std::runtime_error("donor failed to advance adopted signal");
    slot.row_seed = row_seed;
    slot.mutation_rows.push_back(slot.changed_row);
    std::array<std::uint64_t, neuro::fullk::inner / 1024> dirty{};
    for (std::size_t i = 0; i < dirty.size(); ++i)
        dirty[i] = static_cast<std::uint64_t>(slot.changed_row) * neuro::fullk::inner + i * 1024;
    std::size_t rehashed = 0;
    if (pearl_matrix_hash_digest(slot.hash, slot.signal.data(), slot.signal.size(), slot.job_key.data(),
                                 dirty.data(), dirty.size(), slot.commitment_a.data(), &rehashed) != 0 ||
        rehashed != dirty.size())
        throw std::runtime_error("donor failed to advance adopted commitment");
    pearl_derive_noise_seeds(slot.job_key.data(), slot.commitment_a.data(), slot.commitment_b.data(),
                             static_cast<std::uint32_t>(slot.shape.rows),
                             static_cast<std::uint32_t>(slot.shape.cols), slot.cert_version == 3,
                             slot.b_noise_seed.data(), slot.a_noise_seed.data());
    slot.attempt = request.attempt_index;
}

std::vector<std::int8_t> narrow_row(const Slot& slot) {
    const auto* begin = slot.signal.data() + static_cast<std::size_t>(slot.changed_row) * neuro::fullk::inner;
    return {begin, begin + neuro::fullk::inner};
}

void compare(const Slot& slot, const PreparedInput& expected) {
    std::vector<std::int8_t> cached;
    neuro::pearl::copy_cached_signal(expected.signal_stamp, expected.signal_attempt, cached);
    require(slot.job_key == expected.job_key && slot.commitment_a == expected.commitment_a &&
            slot.commitment_b == expected.commitment_b && slot.a_noise_seed == expected.a_noise_seed &&
            slot.b_noise_seed == expected.b_noise_seed && slot.row_seed == expected.row_seed,
            "next signal identity or seeds differ from the real adapter");
    require(slot.shape.rows == expected.noisy.shape.rows && slot.shape.cols == expected.noisy.shape.cols &&
            slot.attempt == expected.signal_attempt && slot.changed_row == expected.changed_row &&
            slot.mutation_rows == expected.mutation_rows && slot.bt_stamp == expected.noisy.bt_resident_stamp,
            "next signal metadata differs from the real adapter");
    require(slot.bt_snapshot && slot.signal == cached && narrow_row(slot) == expected.signal_a,
            "next signal full or narrow A bytes differ from the real adapter");
}

void compare_fused(const Slot& slot, PreparedInput expected) {
    neuro::pearl::fuse_noisy_a(expected);
    neuro::fullk::Input fused;
    fused.shape = slot.shape;
    fused.a.resize(slot.signal.size());
    std::vector<std::uint32_t> pairs(static_cast<std::size_t>(neuro::fullk::inner) * 2);
    pearl_build_perm_pairs_a(slot.a_noise_seed.data(), neuro::fullk::inner,
                             neuro::fullk::rank, pairs.data());
    std::array<std::int8_t, neuro::fullk::rank> uniform{};
    std::array<std::int8_t, neuro::fullk::inner> noise{};
    for (int row = 0; row < slot.shape.rows; ++row) {
        pearl_fuse_noise_row_a_buf(row, neuro::fullk::inner, neuro::fullk::rank,
                                   slot.a_noise_seed.data(), pairs.data(),
                                   slot.signal.data() + static_cast<std::size_t>(row) * neuro::fullk::inner,
                                   fused.a.data() + static_cast<std::size_t>(row) * neuro::fullk::inner,
                                   uniform.data(), noise.data());
    }
    require(fused.a == expected.noisy.a, "fused noisy A differs from the real adapter");
}

Job make_job() {
    Job job;
    job.job_id = "signalnext30";
    job.header = neuro::pearl_golden::fixed_header;
    job.target[2] = 8;
    job.cert_version = 3;
    job.shape = {1536, 5120};
    job.connection = 1;
    return job;
}

int check_count() { return static_cast<int>(checks); }
} // namespace

namespace neuro::proof {
Target scaled_target(const Target& pool_target_be) {
    if (pool_target_be[0] != 0 || pool_target_be[1] != 0 || (pool_target_be[2] & 0xe0u) != 0) {
        throw std::invalid_argument("pool target overflows the 2^19 Pearl work factor");
    }
    Target bound{};
    for (std::size_t i = 0; i + 2 < bound.size(); ++i) {
        const unsigned value = unsigned(pool_target_be[i + 2]) << 3;
        const unsigned low = i + 3 < bound.size() ? unsigned(pool_target_be[i + 3]) >> 5 : 0;
        bound[i] = static_cast<std::uint8_t>(value | low);
    }
    return bound;
}
} // namespace neuro::proof

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const auto root = fs::path(argv[1]) /
        ("run-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    fs::create_directories(root);
    const auto job = make_job();
    MinerLedger ledger(root / "preview.ledger", "signalnext30-test");
    const auto first = ledger.claim(job, false, false);
    require(first.index == 0, "initial claim is not index zero");

    PreparedInput previous;
    for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
        ledger.reserve_attempt(first.series, index);
        previous = neuro::pearl::prepare_zero_b(make_request(job, first.seed, index));
        if (index + 1 != neuro::pearl::max_attempts)
            ledger.finish(first.series, index, AttemptOutcome::miss);
    }
    const auto checkpoint = [&]() {
        std::ifstream input(root / "preview.ledger", std::ios::binary);
        if (!input) throw std::runtime_error("cannot read test checkpoint");
        input.exceptions(std::ios::badbit);
        return std::vector<char>(std::istreambuf_iterator<char>(input), {});
    };
    const auto contents = checkpoint();
    const auto report = ledger.report_json();
    const auto bytes = ledger.bytes();
    const auto frames = ledger.frames();
    const auto preview = ledger.preview_next_seed(job);
    require(preview && *preview != first.seed, "read-only next seed preview failed");
    require(ledger.report_json() == report && ledger.bytes() == bytes && ledger.frames() == frames,
            "seed preview changed the journal");
    require(!contents.empty() && checkpoint() == contents, "preview changed checkpoint bytes");
    const auto next_request = make_request(job, *preview, 0);
    auto cold_job = job;
    cold_job.header[0] ^= 1;
    require(!ledger.preview_next_seed(cold_job) && checkpoint() == contents,
            "unknown job issued a forecast or changed the checkpoint");
    std::vector<std::int8_t> active_before;
    neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, active_before);

    NextSignal next;
    // A data-only test. This tag is deliberately unrelated to series IDs.
    // No Coordinator, admission decision or compute callback is exercised.
    constexpr std::uint64_t tag = 77;
    next.prepare(tag, next_request, previous);
    std::vector<std::int8_t> active_after;
    neuro::pearl::copy_cached_signal(previous.signal_stamp, previous.signal_attempt, active_after);
    require(active_before == active_after,
            "forecast changed the active signal");
    next.cancel();
    require(!next.pending(), "initial forecast was not cancelled before mismatch checks");

    next.prepare(tag, next_request, previous);
    bool duplicate_rejected = false;
    try {
        next.prepare(tag, next_request, previous);
    } catch (const std::logic_error&) { duplicate_rejected = true; }
    require(duplicate_rejected && !next.pending(), "failed preparation retained an earlier result");

    const auto reject = [&](auto mutate, bool admitted) {
        next.prepare(tag, next_request, previous);
        auto request = next_request;
        auto generation = tag;
        mutate(request, generation);
        auto result = next.adopt(generation, request, previous, admitted);
        require(!result && !next.pending(),
                "mismatch, cancellation or denial issued a forecast result");
    };
    reject([&](Request&, std::uint64_t& generation) { ++generation; }, true);
    reject([&](Request& request, std::uint64_t&) { request.seed[0] ^= 1; }, true);
    reject([&](Request& request, std::uint64_t&) { request.header[0] ^= 1; }, true);
    reject([&](Request& request, std::uint64_t&) { request.shape.rows = 1024; }, true);
    reject([&](Request& request, std::uint64_t&) { request.cert_version = 2; }, true);
    reject([&](Request& request, std::uint64_t&) { request.attempt_index = 1; }, true);
    reject([&](Request&, std::uint64_t&) {}, false);
    next.prepare(tag, next_request, previous);
    next.cancel();
    require(!next.pending(), "cancel retained a forecast result");
    bool invalid_rejected = false;
    try {
        auto invalid = next_request;
        invalid.seed.pop_back();
        next.prepare(tag, invalid, previous);
    } catch (const std::invalid_argument&) { invalid_rejected = true; }
    require(invalid_rejected && !next.pending(), "invalid preview input was accepted");

    next.prepare(tag, next_request, previous);
    auto wrong_bt = previous;
    ++wrong_bt.noisy.bt_resident_stamp;
    require(!next.adopt(tag, next_request, wrong_bt, true) && !next.pending(),
            "mismatched Bt stamp issued a forecast result");
    next.prepare(tag, next_request, previous);
    require(!next.adopt(tag, next_request, previous, false) && !next.adopt(tag, next_request, previous, true),
            "denied forecast survived for reuse");

    next.prepare(tag, next_request, previous);
    const auto* slot_address = next.pending_address();
    const auto* signal_address = slot_address->signal.data();
    ledger.finish(first.series, neuro::pearl::max_attempts - 1, AttemptOutcome::miss);
    const auto claimed = ledger.claim(job, false, false);
    require(claimed.index == 0 && claimed.seed == *preview && claimed.series == first.series + 1,
            "ordinary claim differs from read-only preview");
    require(next.pending(), "forecast missing before reservation");
    ledger.reserve_attempt(claimed.series, claimed.index);
    auto adopted = next.adopt(tag, make_request(job, claimed.seed, claimed.index), previous, true);
    require(adopted && adopted.get() == slot_address && adopted->signal.data() == signal_address,
            "adoption moved or copied the prepared A buffer");
    require(!next.adopt(tag, next_request, previous, true), "forecast consumed twice");

    require(checkpoint() != contents, "ordinary claim and reservation did not publish");
    auto expected = neuro::pearl::prepare_zero_b(next_request);
    compare(*adopted, expected);
    compare_fused(*adopted, expected);
    const auto resume_request = make_request(job, claimed.seed, 1);
    advance(*adopted, resume_request);
    expected = neuro::pearl::prepare_zero_b(resume_request);
    compare(*adopted, expected);
    compare_fused(*adopted, expected);

    next.recycle(std::move(adopted));
    auto reused_request = next_request;
    reused_request.seed[31] ^= 0x80;
    // Reuse tests memory only. This synthetic input does not reserve a third series.
    next.prepare(tag, reused_request, expected);
    require(next.pending_address() == slot_address && next.pending_address()->signal.data() == signal_address,
            "reused slot changed its stable owner or A buffer");
    auto reused = next.adopt(tag, reused_request, expected, true);
    require(reused != nullptr, "reused slot failed adoption");
    expected = neuro::pearl::prepare_zero_b(reused_request);
    compare(*reused, expected);
    compare_fused(*reused, expected);

    const auto signal_bytes = reused->signal.size();
    std::weak_ptr<const std::vector<std::int8_t>> view = reused->bt_snapshot;
    next.recycle(std::move(reused));
    require(view.expired(), "spare retained the Bt reader lease");
    // A new header evicts Bt while the old PreparedInput remains intact.
    next.prepare(tag, next_request, expected);
    auto replacement = next_request;
    replacement.header[0] ^= 1;
    auto fresh = neuro::pearl::prepare_zero_b(replacement);
    require(fresh.noisy.bt_resident_stamp != expected.noisy.bt_resident_stamp,
            "test did not replace cached Bt");
    auto stale = next.adopt(tag, next_request, expected, true);
    require(!stale && !next.pending(), "adopt accepted evicted Bt with matching old metadata");

    std::cout << "PASS " << check_count() << " signalnext30 checks; preview journal bytes unchanged; "
              << "A=" << signal_bytes << " bytes; evicted Bt rejected\n";
}
