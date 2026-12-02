// SPDX-License-Identifier: MIT
// Host jackpot message and bound against proof::evaluate_tile. No GPU and no pool.
#include "neuro/jackpot.hpp"
#include "neuro/mining_job.hpp"
#include "neuro/pearl_input.hpp"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {

int checks = 0;

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
    ++checks;
}

neuro::pearl::Request request_128() {
    neuro::pearl::Request request;
    request.shape = {128, 128};
    request.cert_version = 3;
    request.header.assign(neuro::pearl::header_bytes, 0);
    request.seed.assign(neuro::pearl::attempt_seed_bytes, 0);
    for (int i = 0; i < neuro::pearl::header_bytes; ++i)
        request.header[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * 3 + 9) & 255);
    request.seed[0] = 7;
    request.attempt_index = 0;
    return request;
}

neuro::proof::Target easy_target() {
    neuro::proof::Target target{};
    target[2] = 0x1f;
    for (int i = 3; i < 32; ++i) target[static_cast<std::size_t>(i)] = 0xff;
    return target;
}

neuro::host::Job job_128(const neuro::proof::Target& target) {
    neuro::host::Job job;
    job.job_id = "jackpot";
    job.cert_version = 3;
    job.shape = {128, 128};
    job.connection = 1;
    job.target = target;
    return job;
}

void expect_error(neuro::host::Coordinator& coordinator, const neuro::host::Compute& compute,
                  const std::string& fragment) {
    neuro::host::Seed seed{};
    seed[0] = 7;
    const auto result = coordinator.run_attempt(coordinator.publish(job_128({})), seed, 0, compute, {}, true);
    require(result.status == neuro::host::Status::error, "expected an error status");
    require(result.error.find(fragment) != std::string::npos, result.error);
}

}  // namespace

int main() {
    try {
        auto request = request_128();
        auto prepared = neuro::pearl::prepare_zero_b(request);
        require(!prepared.noisy.device_fuse_a && !prepared.noisy.device_jackpot, "host prepare set a device flag");
        const auto arithmetic = neuro::fullk::reference(prepared.noisy);
        require(!arithmetic.jackpot_evaluated && !arithmetic.jackpot_hit && arithmetic.jackpot_row == -1 &&
                    arithmetic.jackpot_col == -1,
                "CPU reference reported a device jackpot");
        const int tiles = static_cast<int>(neuro::fullk::tile_count(request.shape));
        const int tile_cols = request.shape.cols / neuro::fullk::hash_cols;
        const auto hard = neuro::proof::Target{};
        const auto easy = easy_target();
        const auto hard_bound = neuro::proof::scaled_target(hard);
        const auto easy_bound = neuro::proof::scaled_target(easy);
        require(easy_bound[0] == 0xff, "easy scaled bound does not start at 0xFF");
        int hard_first = -1;
        int easy_first = -1;
        for (int tile = 0; tile < tiles; ++tile) {
            std::uint8_t message[64];
            std::uint8_t hash[32];
            neuro::jackpot::tile_message(arithmetic.transcript.data(), tiles, tile, neuro::fullk::milestones, message);
            neuro::noise::keyed_digest_64(prepared.a_noise_seed.data(), message, hash);
            const neuro::proof::Tile anchor{(tile / tile_cols) * neuro::fullk::hash_rows,
                                            (tile % tile_cols) * neuro::fullk::hash_cols};
            const auto evaluated = neuro::proof::evaluate_tile(prepared, arithmetic, anchor, hard);
            require(std::equal(hash, hash + 32, evaluated.hash.begin()), "tile digest differs from evaluate_tile");
            require(neuro::jackpot::hash_at_most(hash, hard_bound.data()) == evaluated.meets_target,
                    "hard target disagrees");
            const auto easy_tile = neuro::proof::evaluate_tile(prepared, arithmetic, anchor, easy);
            require(neuro::jackpot::hash_at_most(hash, easy_bound.data()) == easy_tile.meets_target,
                    "easy target disagrees");
            if (hard_first < 0 && evaluated.meets_target) hard_first = tile;
            if (easy_first < 0 && easy_tile.meets_target) easy_first = tile;
        }
        require(neuro::jackpot::first_tile_at_most(arithmetic.transcript.data(), request.shape.rows, request.shape.cols,
                                                   prepared.a_noise_seed.data(), hard_bound.data()) == hard_first,
                "hard first tile disagrees");
        require(neuro::jackpot::first_tile_at_most(arithmetic.transcript.data(), request.shape.rows, request.shape.cols,
                                                   prepared.a_noise_seed.data(), easy_bound.data()) == easy_first,
                "easy first tile disagrees");
        require(easy_first == 0, "easy bound did not meet on tile 0");
        require(hard_first < 0, "zero bound met a tile");
        neuro::proof::Target overflow{};
        overflow[0] = 1;
        bool rejected = false;
        try {
            (void)neuro::proof::scaled_target(overflow);
        } catch (const std::invalid_argument&) {
            rejected = true;
        }
        require(rejected, "overflowing pool target was accepted");

        neuro::host::Coordinator miss_coordinator;
        bool saw_jackpot = false;
        const auto miss = [&](const neuro::fullk::Input& input) {
            saw_jackpot = input.device_jackpot && input.device_fuse_a && input.jackpot_bound == hard_bound;
            neuro::fullk::Result output;
            output.jackpot_evaluated = true;
            output.jackpot_hit = false;
            return output;
        };
        neuro::host::Seed seed{};
        seed[0] = 7;
        const auto missed = miss_coordinator.run_attempt(miss_coordinator.publish(job_128(hard)), seed, 0, miss, {}, true);
        require(saw_jackpot, "defer did not request a device jackpot");
        require(missed.status == neuro::host::Status::miss && missed.tiles_scanned == static_cast<std::size_t>(tiles) &&
                    !missed.share,
                "device jackpot miss was not accepted");

        neuro::host::Coordinator hit_coordinator;
        const auto false_hit = [](const neuro::fullk::Input& input) {
            neuro::fullk::Result output;
            output.jackpot_evaluated = true;
            output.jackpot_hit = true;
            output.jackpot_row = 0;
            output.jackpot_col = 0;
            output.transcript.assign(neuro::fullk::transcript_words(input.shape), 1u);
            return output;
        };
        expect_error(hit_coordinator, false_hit, "device jackpot tile does not meet the target");

        neuro::host::Coordinator empty_coordinator;
        const auto empty_hit = [](const neuro::fullk::Input&) {
            neuro::fullk::Result output;
            output.jackpot_evaluated = true;
            output.jackpot_hit = true;
            output.jackpot_row = 0;
            output.jackpot_col = 0;
            return output;
        };
        expect_error(empty_coordinator, empty_hit, "invalid arithmetic buffer size");

        std::cout << "jackpot_test checks=" << checks << " tiles=" << tiles
                  << " hard_first=" << hard_first << " easy_first=" << easy_first
                  << " gpu_execution=false live_pool=false\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
