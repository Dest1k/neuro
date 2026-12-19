// SPDX-License-Identifier: MIT
#include "neuro/pearl_input.hpp"
#include "fixtures/pearl_golden.hpp"

#include "blake3.h"
#include "cp_noise.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace pearl = neuro::pearl;
namespace fullk = neuro::fullk;

namespace {

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

pearl::Request request_for(const neuro::pearl_golden::Fixture& fixture) {
    pearl::Request request;
    request.shape = fixture.shape;
    request.header.assign(fixture.header.begin(), fixture.header.end());
    request.seed.assign(fixture.seed.begin(), fixture.seed.end());
    request.cert_version = fixture.cert_version;
    return request;
}

pearl::Digest digest(const void* data, std::size_t count) {
    pearl::Digest result{};
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    blake3_hasher_update(&hasher, data, count);
    blake3_hasher_finalize(&hasher, result.data(), result.size());
    return result;
}

pearl::Digest final_c_digest(const std::vector<std::int32_t>& values) {
    std::vector<std::uint8_t> little_endian(values.size() * 4);
    for (std::size_t i = 0; i < values.size(); ++i) {
        const auto bits = static_cast<std::uint32_t>(values[i]);
        for (unsigned byte = 0; byte < 4; ++byte) {
            little_endian[i * 4 + byte] = static_cast<std::uint8_t>(bits >> (8 * byte));
        }
    }
    return digest(little_endian.data(), little_endian.size());
}

std::size_t check_digest(const pearl::Digest& actual, const pearl::Digest& expected,
                         const std::string& label) {
    for (std::size_t i = 0; i < actual.size(); ++i) {
        if (actual[i] != expected[i]) {
            throw std::runtime_error(label + ": digest mismatch at byte " + std::to_string(i));
        }
    }
    return actual.size();
}

template <typename T>
std::size_t compare_words(const std::vector<T>& actual, const T* expected,
                          std::size_t count, const std::string& label) {
    require(actual.size() == count, label + ": wrong result length");
    require(expected != nullptr || count == 0, label + ": missing fixed expected data");
    for (std::size_t i = 0; i < count; ++i) {
        if (actual[i] != expected[i]) {
            throw std::runtime_error(label + ": mismatch at index " + std::to_string(i));
        }
    }
    return count;
}

void check_signal_layout(const pearl::PreparedInput& prepared, fullk::Shape shape) {
    require(prepared.noisy.shape.rows == shape.rows && prepared.noisy.shape.cols == shape.cols,
            "adapter changed the requested shape");
    require(prepared.signal_a.size() == static_cast<std::size_t>(shape.rows) * fullk::inner &&
            prepared.noisy.a.size() == prepared.signal_a.size(), "A dimensions");
    require(prepared.signal_bt.size() == static_cast<std::size_t>(shape.cols) * fullk::inner &&
            prepared.noisy.bt.size() == prepared.signal_bt.size(), "Bt dimensions");
    require(prepared.changed_row >= 0 && prepared.changed_row < shape.rows, "changed row range");

    bool row_has_nonzero = false;
    for (int row = 0; row < shape.rows; ++row) {
        for (int k = 0; k < fullk::inner; ++k) {
            const int value = prepared.signal_a[static_cast<std::size_t>(row) * fullk::inner + k];
            require(value >= -64 && value <= 63, "A signal outside int7 bounds");
            if (row != prepared.changed_row) require(value == 0, "more than one A row changed");
            else row_has_nonzero = row_has_nonzero || value != 0;
        }
    }
    require(row_has_nonzero, "deterministic changed A row was entirely zero");
    for (const auto value : prepared.signal_bt) require(value == 0, "signal Bt is not zero");
    for (const auto value : prepared.noisy.a) {
        require(value >= -127 && value <= 126, "noisy A outside proven signed-int8 bounds");
    }
    for (const auto value : prepared.noisy.bt) {
        require(value >= -63 && value <= 63, "zero-B noisy Bt outside noise bounds");
    }
}

void contaminate_global_config() {
    // Direct donor calls are only made sequentially in this test. They are not
    // covered by the adapter's private mutex, and no concurrency claim is made.
    pearl_set_cutlass_fused(1);
    pearl_set_contiguous_tiles(0);
    pearl_set_contiguous_tile_shape(4, 64);
}

pearl::Digest current_job_key(const pearl::Request& request) {
    pearl::Digest key{};
    pearl_job_key(request.header.data(), static_cast<int>(request.header.size()), key.data());
    return key;
}

void check_compact_zero_b(pearl::Request request) {
    request.shape = {1536, 5120};
    request.defer_a_noise = request.narrow_deferred = true;
    const std::vector<std::int8_t> zeros(std::size_t(request.shape.cols) * fullk::inner, 0);
    // Start narrow on two different jobs so the dense path cannot prime the
    // cache. The donor builds its chunk tree from an explicit zero matrix.
    for (int job = 0; job < 2; ++job) {
        if (job) request.header[0] ^= 1;
        const auto input = pearl::prepare_zero_b(request);
        const auto key = current_job_key(request);
        pearl::Digest expected{};
        pearl_keyed_digest_int8(zeros.data(), zeros.size(), key.data(), expected.data());
        check_digest(input.commitment_b, expected, "compact zero Bt against donor");
        require(input.signal_bt.empty() && input.noisy.bt.empty(), "narrow input returned Bt");
    }
}

enum class Upload { replay, jump, row, none };

void check_replays(pearl::Request request) {
    request.defer_a_noise = true;
    request.narrow_deferred = true;
    request.seed.assign(pearl::attempt_seed_bytes, 0);
    std::uint64_t stamp = 0;
    const auto check = [&](std::uint32_t attempt, Upload upload) {
        request.attempt_index = attempt;
        const auto input = pearl::prepare_zero_b(request);
        const int rows = request.shape.rows;
        // Recreate A from scratch, then hash all its bytes without the donor tree.
        std::vector<std::int8_t> signal(static_cast<std::size_t>(rows) * fullk::inner);
        std::vector<int> mutations;
        for (std::uint32_t i = 0; i <= attempt; ++i) {
            const auto seed = pearl::derive_row_seed(request.seed, i);
            int row = -1;
            require(pearl_fill_random_a_row(seed.data(), pearl::attempt_seed_bytes, rows,
                                            fullk::inner, signal.data(), &row) == 0,
                    "reference A row generation failed");
            mutations.push_back(row);
        }
        pearl::Digest expected{};
        blake3_hasher hasher;
        blake3_hasher_init_keyed(&hasher, input.job_key.data());
        blake3_hasher_update(&hasher, signal.data(), signal.size());
        blake3_hasher_finalize(&hasher, expected.data(), expected.size());
        check_digest(input.commitment_a, expected, "full keyed A after replay/resume");
        if (request.shape.cols == 5120) {
            // Bt spans 20480 chunks. Stream exactly its zero rows, without
            // padding the donor's smaller trailing subtree to a power of two.
            const std::array<std::int8_t, fullk::inner> zero_row{};
            blake3_hasher_init_keyed(&hasher, input.job_key.data());
            for (int col = 0; col < request.shape.cols; ++col)
                blake3_hasher_update(&hasher, zero_row.data(), zero_row.size());
            blake3_hasher_finalize(&hasher, expected.data(), expected.size());
            check_digest(input.commitment_b, expected, "full keyed compact zero Bt");
        }
        require(input.mutation_rows == mutations && input.changed_row == mutations.back() &&
                    input.signal_attempt == attempt, "wrong replay history");
        require(input.signal_stamp != 0 && (input.signal_stamp != stamp) == (upload == Upload::replay),
                "replay/resume stamp mismatch");
        stamp = input.signal_stamp;
        if (upload == Upload::none) {
            require(input.signal_a.empty(), "duplicate attempt uploaded a signal");
        } else if (upload == Upload::row || (attempt == 0 && input.signal_a.size() == fullk::inner)) {
            const auto offset = static_cast<std::size_t>(mutations.back()) * fullk::inner;
            require(input.signal_a.size() == fullk::inner &&
                        std::equal(input.signal_a.begin(), input.signal_a.end(), signal.data() + offset),
                    "wrong single-row upload after replay");
        } else {
            require(input.signal_a == signal, "wrong full upload after replay/jump");
        }
        return mutations;
    };
    for (const auto shape : std::array<fullk::Shape, 3>{{{1024, 8192}, {1536, 5120}, {8192, 8192}}}) {
        request.shape = shape;
        auto mutations = check(63, Upload::replay);
        if (shape.rows == 1536) {
            require(std::any_of(mutations.begin(), mutations.end(), [](int row) { return row >= 1024; }),
                    "compact replay must mutate the final 2048-chunk subtree");
        }
        if (shape.rows == 1024) {
            std::sort(mutations.begin(), mutations.end());
            require(std::adjacent_find(mutations.begin(), mutations.end()) != mutations.end(),
                    "zero seed fixture must include a repeated row");
        }
        request.seed[0] = 1;
        check(0, Upload::replay);
        check(1, Upload::row);
        check(1, Upload::none);
        check(17, Upload::jump);
        check(2, Upload::replay);
        request.seed[0] = 0;
        check(63, Upload::replay);
    }
    request.header[0] ^= 1;
    check(63, Upload::replay);
}

std::vector<std::int8_t> cached_signal(const pearl::PreparedInput& input) {
    std::vector<std::int8_t> bytes;
    pearl::copy_cached_signal(input.signal_stamp, input.signal_attempt, bytes);
    return bytes;
}

void check_interrupted_signal(pearl::Request request) {
    request.defer_a_noise = request.narrow_deferred = true;
    request.cert_version = 3;
    request.shape = {1536, 5120};
    request.attempt_index = 0;
    const auto reference = pearl::prepare_zero_b(request);
    const auto expected = cached_signal(reference);
    auto previous = request;
    previous.header[0] ^= 0x5a;
    previous.seed[0] ^= 0x55;
    previous.attempt_index = 7;

    // One callback follows the job key. Interrupt the 6 MiB fill at
    // the first block, halfway, and after the final 256 KiB block.
    struct Interrupted {};
    for (int block : {1, 12, 24}) {
        const auto old = pearl::prepare_zero_b(previous);
        int checks = 0;
        try {
            (void)pearl::prepare_zero_b(request, [&] {
                if (++checks == 1 + block) throw Interrupted{};
            });
            throw std::runtime_error("missing callback during cold signal fill");
        } catch (const Interrupted&) {}
        try {
            (void)cached_signal(old);
            throw std::runtime_error("stale signal survived interrupted fill");
        } catch (const std::invalid_argument&) {}

        checks = 0;
        const auto retry = pearl::prepare_zero_b(request, [&] { ++checks; });
        require(checks >= 1 + 24, "missing 256 KiB signal fill callbacks");
        require(retry.signal_stamp && retry.signal_stamp != old.signal_stamp &&
                    cached_signal(retry) == expected && retry.commitment_a == reference.commitment_a,
                "cold signal retry differs from uninterrupted preparation");
        checks = 0;
        const auto hit = pearl::prepare_zero_b(request, [&] { ++checks; });
        require(checks == 2 && hit.signal_stamp == retry.signal_stamp,
                "signal hit repeated the cold fill");
    }
}

void check_finished_signal(pearl::Request request) {
    request.defer_a_noise = request.narrow_deferred = true;
    request.cert_version = 3;
    request.shape = {1536, 5120};
    request.seed.assign(pearl::attempt_seed_bytes, 0);
    const auto reject = [&](const pearl::PreparedInput& input, std::uint64_t stamp) {
        const auto before = cached_signal(input);
        require(!pearl::reset_finished_signal(stamp) && cached_signal(input) == before,
                "rejected reset changed the active signal");
    };
    request.attempt_index = pearl::max_attempts - 2;
    const auto early = pearl::prepare_zero_b(request);
    reject(early, early.signal_stamp);
    request.attempt_index = pearl::max_attempts - 1;
    request.shape = {1024, 8192};
    const auto wide = pearl::prepare_zero_b(request);
    reject(wide, wide.signal_stamp);

    request.shape = {1536, 5120};
    auto other_seed = request, other_job = request;
    other_seed.attempt_index = other_job.attempt_index = 0;
    other_seed.seed[0] ^= 1;
    other_job.header[0] ^= 1;
    for (const auto& next : {request, other_seed, other_job}) {
        // Record the ordinary replay before repeating it through the reset path.
        const auto expected = pearl::prepare_zero_b(next);
        const auto signal = cached_signal(expected);
        const auto finished = pearl::prepare_zero_b(request);
        const auto stamp = finished.signal_stamp;
        reject(finished, 0);
        reject(finished, wide.signal_stamp);
        require(stamp && pearl::reset_finished_signal(stamp), "finished compact signal did not reset");
        bool stale = false;
        try { (void)cached_signal(finished); }
        catch (const std::invalid_argument&) { stale = true; }
        require(stale && !pearl::reset_finished_signal(stamp), "finished stamp survived reset");

        const auto actual = pearl::prepare_zero_b(next);
        require(actual.signal_stamp && actual.signal_stamp != stamp &&
                    actual.signal_stamp != expected.signal_stamp && actual.signal_attempt == next.attempt_index &&
                    actual.signal_a == expected.signal_a && cached_signal(actual) == signal &&
                    actual.mutation_rows == expected.mutation_rows && actual.changed_row == expected.changed_row &&
                    actual.row_seed == expected.row_seed && actual.job_key == expected.job_key &&
                    actual.commitment_a == expected.commitment_a && actual.commitment_b == expected.commitment_b &&
                    actual.a_noise_seed == expected.a_noise_seed && actual.b_noise_seed == expected.b_noise_seed,
                "reset changed the compact replay");
        require(actual.noisy.bt_resident_stamp &&
                    (actual.noisy.bt_resident_stamp == finished.noisy.bt_resident_stamp) ==
                        (next.header == request.header),
                "incorrect Bt reuse after signal reset");
        reject(actual, stamp);
    }
}

void check_proof_panels(pearl::Request request) {
    request.header[0] ^= 0x37;
    request.defer_a_noise = true;
    request.narrow_deferred = true;
    for (const auto shape : std::array<fullk::Shape, 3>{{{128, 128}, {1536, 5120}, {1024, 8192}}}) {
        request.shape = shape;
        request.cert_version = shape.rows == 128 ? 2 : 3;
        request.attempt_index = 0;
        auto narrow = pearl::prepare_zero_b(request);
        require(narrow.signal_a.size() == fullk::inner, "expected a single-row proof input");
        auto dense_request = request;
        dense_request.defer_a_noise = false;
        dense_request.narrow_deferred = false;
        const auto dense = pearl::prepare_zero_b(dense_request);
        const auto check = [&](int row, int col) {
            contaminate_global_config();
            const auto panel = pearl::materialize_proof_panel(narrow, row, col);
            require(panel.shape.rows == 16 && panel.shape.cols == 16 &&
                        panel.bt_resident_stamp == 0 && !panel.device_fuse_a,
                    "expected an independent 16x16 CPU panel");
            compare_words(panel.a, dense.noisy.a.data() + (row / 16 * 16) * fullk::inner,
                          16 * fullk::inner, "proof panel A");
            compare_words(panel.bt, dense.noisy.bt.data() + col * fullk::inner,
                          16 * fullk::inner, "proof panel Bt");
            require(narrow.signal_a == dense.signal_a && narrow.signal_bt.empty() &&
                        narrow.noisy.a.empty() && narrow.noisy.bt.empty() &&
                        narrow.noisy.shape.rows == shape.rows && narrow.noisy.shape.cols == shape.cols,
                    "proof panel changed the original shape or materialized excess data");
        };
        check(narrow.changed_row / 8 * 8, 16);
        check(0, 0);
        narrow = pearl::prepare_zero_b(request);
        require(narrow.signal_a.empty(), "duplicate proof input should be empty");
        check(shape.rows - 8, shape.cols - 16);
    }

    request.shape = {128, 128};
    auto one = pearl::prepare_zero_b(request);
    const auto reject = [](pearl::PreparedInput input, int row, int col, const char* label) {
        try {
            (void)pearl::materialize_proof_panel(input, row, col);
        } catch (const std::invalid_argument&) {
            return;
        }
        throw std::runtime_error(std::string("proof panel accepted ") + label);
    };
    reject(one, -8, 0, "negative row");
    reject(one, 0, -16, "negative column");
    reject(one, 4, 0, "misaligned row");
    reject(one, 0, 8, "misaligned column");
    reject(one, 128, 0, "row beyond shape");
    reject(one, 0, std::numeric_limits<int>::max(), "column beyond shape");
    const auto invalid = [&](auto mutate, const char* label) {
        auto input = one;
        mutate(input);
        reject(input, 0, 0, label);
    };
    require(one.signal_a.size() == fullk::inner, "expected a fresh signal row");
    invalid([](auto& p) { p.signal_a.front() ^= 1; }, "corrupt single row");
    invalid([](auto& p) { p.signal_a.pop_back(); }, "partial single row");
    invalid([](auto& p) { p.signal_bt.push_back(0); }, "explicit Bt signal");
    invalid([](auto& p) { p.noisy.a.push_back(0); }, "preexisting noisy A");
    invalid([](auto& p) { p.noisy.bt.push_back(0); }, "preexisting noisy Bt");
    invalid([](auto& p) { p.noisy.shape.rows = 256; }, "different row count");
    invalid([](auto& p) { p.noisy.shape.cols = 256; }, "different column count");
    invalid([](auto& p) { p.signal_stamp = 0; }, "missing signal stamp");
    invalid([](auto& p) { p.noisy.bt_resident_stamp = 0; }, "missing Bt stamp");
    invalid([](auto& p) { ++p.signal_attempt; }, "wrong attempt");
    invalid([](auto& p) { p.changed_row = -1; }, "wrong changed row");
    invalid([](auto& p) { p.mutation_rows.clear(); }, "wrong mutation history");
    invalid([](auto& p) { p.job_key[0] ^= 1; }, "wrong job key");
    invalid([](auto& p) { p.row_seed[0] ^= 1; }, "wrong row seed");
    invalid([](auto& p) { p.a_noise_seed[0] ^= 1; }, "wrong A noise seed");
    invalid([](auto& p) { p.b_noise_seed[0] ^= 1; }, "wrong B noise seed");
    invalid([](auto& p) { p.commitment_a[0] ^= 1; }, "wrong A commitment");
    invalid([](auto& p) { p.commitment_b[0] ^= 1; }, "wrong B commitment");

    request.attempt_index = 7;
    auto replay = pearl::prepare_zero_b(request);
    require(replay.signal_stamp == one.signal_stamp && replay.signal_a.size() == 128 * fullk::inner,
            "expected a full upload under the same stamp");
    reject(one, 0, 0, "earlier attempt under the same stamp");
    replay.signal_a.back() ^= 1;
    reject(replay, 0, 0, "corrupt full signal outside selected panel");
    replay.signal_a.back() ^= 1;
    (void)pearl::materialize_proof_panel(replay, 8, 0);
    request.cert_version = 2;
    auto rebound = pearl::prepare_zero_b(request);
    require(rebound.signal_stamp == replay.signal_stamp &&
                rebound.noisy.bt_resident_stamp != replay.noisy.bt_resident_stamp,
            "expected only Bt binding to change");
    reject(replay, 0, 0, "stale Bt after certificate change");
    request.seed[0] ^= 1;
    (void)pearl::prepare_zero_b(request);
    reject(rebound, 0, 0, "stale A after seed change");
}

std::size_t check_invalid_requests(const pearl::Request& valid) {
    using Mutation = std::function<void(pearl::Request&)>;
    std::vector<Mutation> mutations;
    for (const std::size_t size : {std::size_t(0), std::size_t(75), std::size_t(77)}) {
        mutations.emplace_back([size](auto& request) { request.header.resize(size); });
    }
    for (const std::size_t size : {std::size_t(0), std::size_t(31), std::size_t(33)}) {
        mutations.emplace_back([size](auto& request) { request.seed.resize(size); });
    }
    for (const auto shape : std::array<fullk::Shape, 31>{{
             {0, 128}, {-128, 128}, {16, 128}, {127, 128}, {129, 128},
             {128, 0}, {128, 16}, {128, 127}, {128, 129},
             {1152, 128}, {128, 1152},
             {1024, 1152}, {1024, 3072}, {1024, 4224}, {896, 2048}, {896, 4096},
             {1024, 12288}, {1024, 16512}, {896, 8192}, {896, 16384},
             {1408, 5120}, {1664, 5120}, {1536, 4992}, {1536, 5248},
             {1152, 8192}, {3072, 8192}, {8192, 8320}, {8192, 16384}, {16384, 8192},
             {std::numeric_limits<int>::max(), 128},
             {128, std::numeric_limits<int>::min()}}}) {
        mutations.emplace_back([shape](auto& request) { request.shape = shape; });
    }
    for (const int version : {-1, 0, 1, 4, std::numeric_limits<int>::max()}) {
        mutations.emplace_back([version](auto& request) { request.cert_version = version; });
    }
    for (const auto tile : std::array<fullk::Shape, 5>{{
             {4, 16}, {8, 8}, {16, 16}, {8, 32}, {0, 16}}}) {
        mutations.emplace_back([tile](auto& request) {
            request.tile_rows = tile.rows;
            request.tile_cols = tile.cols;
        });
    }

    contaminate_global_config();
    const auto before = current_job_key(valid);
    for (const auto& mutation : mutations) {
        auto request = valid;
        mutation(request);
        bool rejected = false;
        try {
            (void)pearl::prepare_zero_b(request);
        } catch (const std::invalid_argument&) {
            rejected = true;
        }
        require(rejected, "malformed request accepted");
        require(current_job_key(valid) == before,
                "invalid request mutated donor config before validation");
    }
    return mutations.size();
}

}  // namespace

int main() {
    try {
        std::size_t fixtures = 0;
        std::size_t digest_bytes = 0;
        std::size_t transcript_words = 0;
        std::size_t final_cells = 0;
        std::size_t matrix_bytes_hashed = 0;

        for (const auto& fixture : neuro::pearl_golden::fixtures) {
            const auto request = request_for(fixture);
            const auto prepared = pearl::prepare_zero_b(request);
            const std::string name = fixture.name;
            check_signal_layout(prepared, fixture.shape);
            require(prepared.changed_row == fixture.changed_row, name + ": wrong changed row");

            digest_bytes += check_digest(prepared.job_key, fixture.job_key, name + " job key");
            digest_bytes += check_digest(prepared.commitment_a, fixture.commitment_a, name + " A commitment");
            digest_bytes += check_digest(prepared.commitment_b, fixture.commitment_b, name + " Bt commitment");
            digest_bytes += check_digest(prepared.b_noise_seed, fixture.b_noise_seed, name + " B noise seed");
            digest_bytes += check_digest(prepared.a_noise_seed, fixture.a_noise_seed, name + " A noise seed");

            auto bound_a = prepared.commitment_a;
            auto bound_b = prepared.commitment_b;
            if (request.cert_version == 3) {
                pearl_bind_root_a(prepared.commitment_a.data(),
                                  static_cast<std::uint32_t>(request.shape.rows), bound_a.data());
                pearl_bind_root_b(prepared.commitment_b.data(),
                                  static_cast<std::uint32_t>(request.shape.cols), bound_b.data());
            }
            digest_bytes += check_digest(bound_a, fixture.bound_a, name + " bound A");
            digest_bytes += check_digest(bound_b, fixture.bound_b, name + " bound Bt");

            digest_bytes += check_digest(digest(prepared.signal_a.data(), prepared.signal_a.size()),
                                          fixture.signal_a_hash, name + " signal A bytes");
            digest_bytes += check_digest(digest(prepared.signal_bt.data(), prepared.signal_bt.size()),
                                          fixture.signal_bt_hash, name + " signal Bt bytes");
            digest_bytes += check_digest(digest(prepared.noisy.a.data(), prepared.noisy.a.size()),
                                          fixture.noisy_a_hash, name + " noisy A bytes");
            digest_bytes += check_digest(digest(prepared.noisy.bt.data(), prepared.noisy.bt.size()),
                                          fixture.noisy_bt_hash, name + " noisy Bt bytes");
            matrix_bytes_hashed += prepared.signal_a.size() + prepared.signal_bt.size() +
                                   prepared.noisy.a.size() + prepared.noisy.bt.size();

            const auto reference = fullk::reference(prepared.noisy);
            const auto emulated = fullk::emulate_warp(prepared.noisy);
            require(fixture.transcript_count == fullk::transcript_words(fixture.shape),
                    name + ": fixed transcript dimensions");
            transcript_words += compare_words(reference.transcript, fixture.transcript,
                                               fixture.transcript_count, name + " reference transcript");
            transcript_words += compare_words(emulated.transcript, fixture.transcript,
                                               fixture.transcript_count, name + " emulator transcript");
            require(reference.final_c.size() ==
                        static_cast<std::size_t>(fixture.shape.rows) * fixture.shape.cols,
                    name + ": final C dimensions");
            final_cells += compare_words(emulated.final_c, reference.final_c.data(),
                                          reference.final_c.size(), name + " final C paths");
            digest_bytes += check_digest(final_c_digest(reference.final_c),
                                          fixture.final_c_hash, name + " reference final C fingerprint");
            digest_bytes += check_digest(final_c_digest(emulated.final_c),
                                          fixture.final_c_hash, name + " emulator final C fingerprint");
            ++fixtures;
        }
        require(fixtures == 3, "expected all three independent Pearl input fixtures");

        const auto& first = neuro::pearl_golden::fixtures.front();
        const auto valid = request_for(first);
        const auto invalid_count = check_invalid_requests(valid);
        require(current_job_key(valid) != first.job_key, "config contamination fixture was ineffective");
        const auto restored = pearl::prepare_zero_b(valid);
        require(restored.job_key == first.job_key, "adapter failed to reset contaminated donor config");
        require(digest(restored.noisy.a.data(), restored.noisy.a.size()) == first.noisy_a_hash &&
                digest(restored.noisy.bt.data(), restored.noisy.bt.size()) == first.noisy_bt_hash,
                "config reset/replay changed the noisy matrices");

        auto later = valid;
        later.attempt_index = 7;
        const auto seventh = pearl::prepare_zero_b(later);
        require(seventh.b_noise_seed == restored.b_noise_seed, "B noise seed changed across attempts");
        require(seventh.noisy.bt == restored.noisy.bt, "zero-B noisy Bt changed across attempts");
        require(seventh.noisy.a != restored.noisy.a, "noisy A was identical across attempts");
        require(restored.noisy.bt_resident_stamp != 0 &&
                    seventh.noisy.bt_resident_stamp == restored.noisy.bt_resident_stamp,
                "Bt resident stamp was not stable for one zero-B job");
        auto shifted = valid;
        shifted.header[0] = static_cast<std::uint8_t>(shifted.header[0] ^ 0x5a);
        const auto other = pearl::prepare_zero_b(shifted);
        require(other.noisy.bt != restored.noisy.bt, "a different header reused noisy Bt");
        require(other.noisy.bt_resident_stamp != restored.noisy.bt_resident_stamp,
                "a different header reused the Bt stamp");
        check_compact_zero_b(valid);
        check_replays(valid);
        check_finished_signal(valid);
        check_interrupted_signal(valid);
        check_proof_panels(valid);

        std::cout << "{\"schema\":\"neuro.pearl_input_test.v1\",\"status\":\"PASS\","
                     "\"kind\":\"cpu_pearl_input_and_arithmetic\","
                     "\"gpu_execution_observed\":false,\"proof_verified\":false,"
                     "\"mining_evidence\":false,\"fixture_count\":" << fixtures
                  << ",\"digest_bytes_checked\":" << digest_bytes
                  << ",\"matrix_bytes_fingerprinted\":" << matrix_bytes_hashed
                  << ",\"transcript_words_checked\":" << transcript_words
                  << ",\"final_c_values_checked\":" << final_cells
                  << ",\"invalid_requests_rejected\":" << invalid_count
                  << ",\"global_config_reset_checked\":true}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "Pearl input check failed: " << error.what() << '\n';
        return 1;
    }
}

