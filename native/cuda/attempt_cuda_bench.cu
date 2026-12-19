// SPDX-License-Identifier: MIT
// Host wall time for 64 zero-B attempts. The host-fused path uploads noisy A.
// The device-fused path keeps signal resident and fuses A on the GPU.
// Not a hashrate and not a pool share.
#include "neuro/jackpot.hpp"
#include "jackpot.cuh"
#ifdef NEURO_GB202GEO1
#include "noise_fuse.cuh"
#endif
#include "neuro/mining_cuda.hpp"
#include "neuro/pearl_input.hpp"

#include <cp_noise.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

neuro::pearl::Request request_1024() {
    neuro::pearl::Request request;
    request.shape = {1024, 1024};
    request.cert_version = 3;
    request.header.assign(neuro::pearl::header_bytes, 0);
    request.seed.assign(neuro::pearl::attempt_seed_bytes, 0);
    for (int i = 0; i < neuro::pearl::header_bytes; ++i)
        request.header[static_cast<std::size_t>(i)] = static_cast<std::uint8_t>((i * 7 + 11) & 255);
    for (int i = 0; i < neuro::pearl::attempt_seed_bytes; ++i)
        request.seed[static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((i * i * 13 + i * 17 + 29) & 255);
    return request;
}

std::uint64_t transcript_digest(const std::vector<std::uint32_t>& words) {
    std::uint64_t mix = 14695981039346656037ull;
    for (const std::uint32_t word : words) {
        mix ^= word;
        mix *= 1099511628211ull;
    }
    return mix;
}

enum class Path { host_fused, device_fused, device_jackpot };

neuro::fullk::Input device_input(neuro::pearl::PreparedInput& prepared, std::uint32_t index, bool jackpot) {
    neuro::fullk::Input input = prepared.noisy;
    input.device_fuse_a = true;
    input.signal_a.swap(prepared.signal_a);
    input.a_noise_seed = prepared.a_noise_seed;
    std::copy(PEARL_SEED_LABEL_A, PEARL_SEED_LABEL_A + 32, input.a_noise_label.begin());
    input.signal_stamp = prepared.signal_stamp;
    input.signal_attempt = index;
    input.changed_row = prepared.changed_row;
    input.device_jackpot = jackpot;
    return input;
}

std::uint64_t run_sample(Path path, std::vector<std::uint64_t>& digests, double& prepare_seconds,
                         double& compute_seconds) {
    const bool defer = path != Path::host_fused;
    const bool jackpot = path == Path::device_jackpot;
    auto request = request_1024();
    request.defer_a_noise = defer;
    request.narrow_deferred = defer;
    std::uint64_t sink = 0;
    prepare_seconds = 0;
    compute_seconds = 0;
    digests.assign(neuro::pearl::max_attempts, 0);
    for (std::uint32_t index = 0; index < neuro::pearl::max_attempts; ++index) {
        request.attempt_index = index;
        const auto prepare_started = std::chrono::steady_clock::now();
        auto prepared = neuro::pearl::prepare_zero_b(request);
        prepare_seconds += std::chrono::duration<double>(std::chrono::steady_clock::now() - prepare_started).count();
        neuro::fullk::Input input = prepared.noisy;
        if (defer) input = device_input(prepared, index, jackpot);
        const auto compute_started = std::chrono::steady_clock::now();
        const auto output = neuro::host::compute_cuda(input, 0);
        compute_seconds += std::chrono::duration<double>(std::chrono::steady_clock::now() - compute_started).count();
        if (defer) prepared.signal_a.swap(input.signal_a);
        if (jackpot) {
            if (!output.jackpot_evaluated || output.jackpot_hit || !output.transcript.empty())
                throw std::runtime_error("device jackpot miss downloaded or reported a hit");
        } else {
            if (output.transcript.empty()) throw std::runtime_error("empty transcript");
            digests[index] = transcript_digest(output.transcript);
            sink += output.transcript.front();
        }
        sink += prepared.commitment_a[0];
        sink += prepared.commitment_b[0];
    }
    return sink;
}

neuro::fullk::Shape audit_shape(int argc, char** argv) {
    if (argc == 2) return {1536, 5120};
#ifdef NEURO_GB202GEO1
    if (argc == 3 && std::strcmp(argv[2], "--gb202geo1") == 0) return {1536, 6016};
#endif
    throw std::invalid_argument("unsupported compact audit option");
}

void audit_compact_reload(neuro::fullk::Shape shape) {
    constexpr std::size_t row = neuro::fullk::inner;
    constexpr std::size_t matrix = 1536 * row;
    struct Step {
        const char* name;
        std::uint32_t attempt;
        std::size_t signal_bytes;
        bool reclaim = false;
        bool new_seed = false;
    };
    constexpr Step steps[] = {
        {"initial", 0, row},
        {"advance", 1, row},
        {"repeat", 1, 0},
        {"reload_one_row", 2, row, true},
        {"jump", 44, matrix},
        {"collision", 45, row},
        {"last_slot", 63, matrix},
        {"reload_empty", 63, 0, true},
        {"rewind", 7, matrix},
        {"seed_switch", 0, row, false, true},
    };
    constexpr std::size_t cases = sizeof(steps) / sizeof(steps[0]);
    const auto words = neuro::fullk::transcript_words(shape);
    const auto tiles = neuro::fullk::tile_count(shape);
    // A dense call changes the resident layout. Keep the sparse sequence
    // uninterrupted until all cache transitions have been exercised.
    std::vector<std::vector<std::uint32_t>> sparse(cases);
    std::size_t compared = 0, nonzero_winners = 0;
    for (const bool packed : {true, false}) {
        auto request = request_1024();
        request.shape = shape;
        request.defer_a_noise = request.narrow_deferred = packed;
        for (std::size_t i = 0; i < cases; ++i) {
            const auto& step = steps[i];
            try {
                if (step.new_seed) request.seed[0] ^= 1;
                request.attempt_index = step.attempt;
                if (packed && step.reclaim) neuro::host::reclaim_idle_cuda_context();
                auto prepared = neuro::pearl::prepare_zero_b(request);
                if (packed) {
                    if (prepared.signal_a.size() != step.signal_bytes ||
                        prepared.mutation_rows.size() != step.attempt + 1 ||
                        !prepared.noisy.a.empty() || !prepared.noisy.bt.empty())
                        throw std::runtime_error("unexpected narrow input, signal bytes=" +
                                                 std::to_string(prepared.signal_a.size()));
                    // This fixed seed writes logical row 638 at attempts 8 and 45.
                    if (step.attempt == 45 && (prepared.mutation_rows[8] != 638 ||
                                               prepared.changed_row != 638))
                        throw std::runtime_error("missing expected row collision");
                    auto input = device_input(prepared, step.attempt, false);
                    input.signal_rows = prepared.mutation_rows;
                    sparse[i] = neuro::host::compute_cuda(input, 0).transcript;
                    if (sparse[i].size() != words)
                        throw std::runtime_error("incomplete sparse transcript");
                    const auto read_winner = [&] {
#if defined(NEURO_PININDEX44)
                        return neuro::host::detail::compute_pinned_winner(input, 0);
#else
                        return neuro::host::compute_cuda(input, 0, neuro::host::TranscriptDownload::winner);
#endif
                    };
                    input.device_jackpot = true;
                    // At this fixed bound the selected tile need not be tile zero.
                    input.jackpot_bound[1] = 16;
                    const auto full = neuro::host::compute_cuda(input, 0);
                    const auto hit = read_winner();
                    if (!full.jackpot_evaluated || !full.jackpot_hit || full.winner ||
                        full.transcript != sparse[i] || !hit.jackpot_evaluated || !hit.jackpot_hit ||
                        hit.jackpot_row != full.jackpot_row || hit.jackpot_col != full.jackpot_col ||
                        !hit.winner || !hit.transcript.empty() || !hit.final_c.empty() ||
                        hit.winner->shape.rows != shape.rows || hit.winner->shape.cols != shape.cols ||
                        hit.winner->row != full.jackpot_row || hit.winner->col != full.jackpot_col)
                        throw std::runtime_error("winner metadata or dense replay mismatch");
                    const auto index = std::size_t(hit.jackpot_row / 8) * (shape.cols / 16) +
                                       hit.jackpot_col / 16;
                    if (index >= tiles) throw std::runtime_error("winner outside panel");
                    const int cpu = neuro::jackpot::first_tile_at_most(
                        sparse[i].data(), shape.rows, shape.cols, input.a_noise_seed.data(),
                        input.jackpot_bound.data());
                    if (cpu < 0 || static_cast<std::size_t>(cpu) != index)
                        throw std::runtime_error("device winner differs from CPU scan");
                    if (index) ++nonzero_winners;
                    for (std::size_t j = 0; j < hit.winner->words.size(); ++j)
                        if (hit.winner->words[j] != sparse[i][j * tiles + index])
                            throw std::runtime_error("winner milestone mismatch");
                    input.jackpot_bound.fill(0);
                    const auto miss = read_winner();
                    if (!miss.jackpot_evaluated || miss.jackpot_hit || miss.winner || !miss.transcript.empty())
                        throw std::runtime_error("miss retained a winning transcript");
                } else {
                    // Upload the complete CPU-fused matrices, bypassing packed rows.
                    auto& dense = prepared.noisy;
                    dense.bt_resident_stamp = 0;
                    const auto reference = neuro::host::compute_cuda(dense, 0);
                    if (reference.transcript.size() != words)
                        throw std::runtime_error("incomplete dense transcript");
                    const auto diff = std::mismatch(sparse[i].begin(), sparse[i].end(),
                                                    reference.transcript.begin());
                    if (diff.first != sparse[i].end()) {
                        const auto offset = static_cast<std::size_t>(diff.first - sparse[i].begin());
                        throw std::runtime_error("milestone=" + std::to_string(offset / tiles) +
                                                 " tile=" + std::to_string(offset % tiles) +
                                                 " sparse=" + std::to_string(*diff.first) +
                                                 " dense=" + std::to_string(*diff.second));
                    }
                    compared += words;
                }
            } catch (const std::exception& error) {
                throw std::runtime_error(std::string("compact_reload ") + (packed ? "sparse " : "dense ") +
                                         step.name + " attempt=" + std::to_string(step.attempt) +
                                         " " + error.what());
            }
        }
    }
    if (!nonzero_winners) throw std::runtime_error("no nonzero winner offsets exercised");
    std::cout << "bench=compact_reload shape=1536x" << shape.cols << " cases=" << cases
              << " nonzero_winners=" << nonzero_winners
              << " words_per_case=" << words << " compared_words=" << compared
              << " transcript_equal=true gpu_execution_observed=true live_pool=false\n";
}

__global__ void audit_digests_kernel(JackpotScan scan, std::uint8_t* output) {
    const int tile = static_cast<int>(blockIdx.x * blockDim.x + threadIdx.x);
    if (tile < scan.tiles) jackpot_tile_digest<true>(scan, tile, output + tile * 32);
}

void audit_digests(const std::vector<std::uint32_t>& transcript, const neuro::pearl::Digest& seed,
                   neuro::fullk::Shape shape) {
    const int tiles = static_cast<int>(neuro::fullk::tile_count(shape));
    static_assert(neuro::fullk::milestones == 32);
    if (transcript.size() != tiles * 32u) throw std::runtime_error("unexpected audit field");
    const auto checked = [](cudaError_t status) {
        if (status != cudaSuccess) throw std::runtime_error(cudaGetErrorString(status));
    };
    const std::size_t input_bytes = tiles * 32u * sizeof(std::uint32_t);
    const std::size_t output_bytes = tiles * 32u;
    std::vector<std::uint8_t> actual(output_bytes);
    std::uint32_t* device = nullptr;
    checked(cudaMalloc(&device, input_bytes + output_bytes));
    std::unique_ptr<std::uint32_t, decltype(&cudaFree)> owner(device, &cudaFree);
    auto* out = reinterpret_cast<std::uint8_t*>(device + transcript.size());
    checked(cudaMemcpy(device, transcript.data(), input_bytes, cudaMemcpyHostToDevice));
    JackpotScan scan{device, nullptr, tiles, {}, {}};
    std::memcpy(scan.seed, seed.data(), sizeof scan.seed);
    audit_digests_kernel<<<(tiles + 127) / 128, 128>>>(scan, out);
    checked(cudaGetLastError());
    checked(cudaMemcpy(actual.data(), out, output_bytes, cudaMemcpyDeviceToHost));
    for (int tile = 0; tile < tiles; ++tile) {
        std::uint8_t message[64], expected[32];
        neuro::jackpot::tile_message(transcript.data(), tiles, tile, 32, message);
        neuro::noise::keyed_digest_64(seed.data(), message, expected);
        if (!std::equal(expected, expected + 32, actual.data() + tile * 32))
            throw std::runtime_error("fixed schedule digest mismatch at tile " + std::to_string(tile));
    }
#ifdef NEURO_GB202GEO1
    // A normal hit is often near the start. Force the only match to the
    // final tile, then exercise the actual fused previous-transcript scan.
    if (neuro::fullk::gb202geo1_extent(shape.rows, shape.cols)) {
        int minimum = 0;
        std::fill_n(scan.bound, 32, 0xff);
        for (int tile = 0; tile < tiles; ++tile) {
            const auto* hash = actual.data() + tile * 32;
            if (neuro::jackpot::hash_at_most(hash, scan.bound)) {
                std::reverse_copy(hash, hash + 32, scan.bound);
                minimum = tile;
            }
        }
        auto moved = transcript;
        for (int step = 0; step < neuro::fullk::milestones; ++step)
            std::swap(moved[step * tiles + minimum], moved[step * tiles + tiles - 1]);
        if (neuro::jackpot::first_tile_at_most(moved.data(), shape.rows, shape.cols, scan.seed,
                                                scan.bound) != tiles - 1)
            throw std::runtime_error("fused scan fixture lacks a unique final winner");
        checked(cudaMemcpy(device, moved.data(), input_bytes, cudaMemcpyHostToDevice));
        // Reuse the digest output as aligned scratch after the blocking copy.
        scan.winner = reinterpret_cast<unsigned*>(out);
        auto* pairs = reinterpret_cast<std::uint32_t*>(out + 16);
        auto* uniform = reinterpret_cast<std::int8_t*>(pairs + neuro::fullk::inner * 2);
        if (output_bytes < 16 + neuro::fullk::inner * 2 * sizeof(*pairs) +
                               shape.rows * neuro::fullk::rank)
            throw std::runtime_error("insufficient scan scratch");
        checked(cudaMemset(scan.winner, 0xff, sizeof(unsigned)));
        constexpr int inner = neuro::fullk::inner;
        constexpr int slots = neuro::pearl::max_attempts;
        std::int8_t* signal = nullptr;
        checked(cudaMalloc(&signal, (slots + shape.rows) * inner));
        std::unique_ptr<std::int8_t, decltype(&cudaFree)> storage(signal, &cudaFree);
        checked(cudaMemset(signal, 0, slots * inner));
        CompactRows rows{};
        checked(launch_fuse_noisy_a(signal, scan.seed, PEARL_SEED_LABEL_A, shape.rows, inner,
                                    neuro::fullk::rank, pairs, uniform, signal + slots * inner,
                                    nullptr, &rows, true, &scan));
        unsigned winner = 0;
        checked(cudaMemcpy(&winner, scan.winner, sizeof(winner), cudaMemcpyDeviceToHost));
        if (winner != static_cast<unsigned>(tiles - 1))
            throw std::runtime_error("fused scan missed final tile");
        std::cout << "fused_synthetic_last_winner=" << winner << '\n';
    }
#endif
}

void audit_compact_batch(neuro::fullk::Shape shape) {
    constexpr std::uint32_t group = 32;
    constexpr std::uint32_t attempts = neuro::pearl::max_attempts;
    static_assert(attempts == 2 * group);
    auto request = request_1024();
    request.shape = shape;
    request.defer_a_noise = request.narrow_deferred = true;
    const auto panel = [&](std::uint32_t i, bool scan) {
        request.attempt_index = i;
        auto prepared = neuro::pearl::prepare_zero_b(request);
        auto input = device_input(prepared, i, scan);
        input.signal_rows = prepared.mutation_rows;
        return input;
    };

    // Independent launch per attempt, no device jackpot. Keep only the CPU
    // selection, not 64 copies of the 7.5 MiB milestone buffer.
    struct Expected {
        neuro::pearl::Digest seed{}, bound{};
        int tile = -1;
    };
    std::array<Expected, attempts> expected{};
    const auto words = neuro::fullk::transcript_words(shape);
    int misses = 0, nonzero = 0;
    for (std::uint32_t i = 0; i < attempts; ++i) {
        const auto input = panel(i, false);
        const auto result = neuro::host::compute_cuda(input, 0);
        if (result.transcript.size() != words || result.jackpot_evaluated || result.winner)
            throw std::runtime_error("incomplete compact batch reference");
        auto& ref = expected[i];
        ref.seed = input.a_noise_seed;
        if (i == 0 || i == attempts - 1) audit_digests(result.transcript, ref.seed, shape);
        if (i && ref.seed == expected[i - 1].seed)
            throw std::runtime_error("repeated compact batch noise seed");
        // Alternate misses, tile zero and different nontrivial bounds.
        if (i % 8 == 2) ref.bound.fill(0xff);
        else if (i % 8 != 1) ref.bound[1] = static_cast<std::uint8_t>(32 + 2 * i);
        ref.tile = neuro::jackpot::first_tile_at_most(result.transcript.data(), shape.rows,
                                                      shape.cols, ref.seed.data(), ref.bound.data());
        if ((i % 8 == 1) != (ref.tile == -1) || (i % 8 == 2 && ref.tile != 0))
            throw std::runtime_error("unexpected compact batch CPU selection");
        if (ref.tile < 0) ++misses;
        if (ref.tile > 0) ++nonzero;
    }
    if (!nonzero) throw std::runtime_error("missing nonzero compact batch winners");

    struct ProducerFailure {};
    std::size_t compared = 0;
    const auto check = [&](std::uint32_t first, std::uint32_t count,
                           std::uint32_t supplied, bool fail = false) {
        // The producer only promises a panel until the next call. Overwrite
        // that very object, including on early termination.
        neuro::fullk::Input slot;
        std::uint32_t calls = 0, pending = 0;
        const auto next = [&]() -> const neuro::fullk::Input* {
            const auto offset = calls++;
            if (offset >= count || offset > supplied)
                throw std::runtime_error("compact batch requested an extra panel");
            if (offset == supplied) {
                slot = {};
                if (fail) throw ProducerFailure{};
                return nullptr;
            }
            const auto i = first + offset;
            slot = panel(i, true);
            if (slot.a_noise_seed != expected.at(i).seed)
                throw std::runtime_error("compact batch seed changed on replay");
            slot.jackpot_bound = expected[i].bound;
            return &slot;
        };
        try {
            const auto hits = neuro::host::scan_cuda_batch(count, next, 0, [&] { ++pending; });
            if (fail || calls != supplied + (count != supplied) || hits.size() != supplied ||
                pending != static_cast<std::uint32_t>(count == supplied))
                throw std::runtime_error("incorrect compact batch completion");
            for (std::uint32_t j = 0; j < supplied; ++j) {
                if (hits[j] != expected[first + j].tile)
                    throw std::runtime_error("compact batch winner mismatch at attempt " +
                                             std::to_string(first + j));
                ++compared;
            }
        } catch (const ProducerFailure&) {
            if (!fail || calls != supplied + 1 || pending)
                throw std::runtime_error("incorrect compact batch failure handling");
        }
    };
    check(0, 1, 1);
    check(1, 3, 3);
    check(4, 7, 3);
    check(7, 6, 1);
    check(8, 6, 3, true);
    check(11, 4, 4); // Continue on the same stream after the producer failed.
    check(0, group, group);
    check(group, group, group);
    std::cout << "bench=compact_batch_check shape=1536x" << shape.cols << " reference_attempts=" << attempts
              << " reference_misses=" << misses << " reference_nonzero=" << nonzero
              << " compared_indices=" << compared << " checked_digests=" << (2 * neuro::fullk::tile_count(shape))
              << " winners_equal=true gpu_execution_observed=true live_pool=false\n";
}

void audit_attempt0() {
    auto request = request_1024();
    request.defer_a_noise = true;
    request.narrow_deferred = true;
    request.attempt_index = 0;
    auto prepared = neuro::pearl::prepare_zero_b(request);
    auto input = device_input(prepared, 0, false);
    const auto output = neuro::host::compute_cuda(input, 0);
    if (output.transcript.size() != neuro::fullk::transcript_words(request.shape))
        throw std::runtime_error("attempt 0 did not download the transcript");
    const auto* words = output.transcript.data();
    const auto* seed = prepared.a_noise_seed.data();
    const neuro::fullk::Shape shape = request.shape;
    const int tiles = static_cast<int>(neuro::fullk::tile_count(shape));
    const auto match = [&](const char* name, const std::uint8_t bound[32]) {
        const int cpu = neuro::jackpot::first_tile_at_most(words, shape.rows, shape.cols, seed, bound);
        const int gpu = neuro::host::scan_resident_jackpot(seed, bound, shape, 0);
        if (cpu != gpu)
            throw std::runtime_error(std::string(name) + " cpu=" + std::to_string(cpu) +
                                     " gpu=" + std::to_string(gpu));
        return cpu;
    };
    std::uint8_t easy[32];
    std::fill(easy, easy + 32, static_cast<std::uint8_t>(0xff));
    if (match("bound_ff", easy) != 0) throw std::runtime_error("bound 0xFF was not tile 0");
    std::uint8_t hard[32] = {};
    const int hard_index = match("bound_00", hard);
    const int selected[] = {0, 17, 100, tiles - 1};
    for (const int tile : selected) {
        std::uint8_t message[64];
        std::uint8_t hash[32];
        std::uint8_t bound[32];
        neuro::jackpot::tile_message(words, tiles, tile, neuro::fullk::milestones, message);
        neuro::noise::keyed_digest_64(seed, message, hash);
        for (int byte = 0; byte < 32; ++byte) bound[byte] = hash[31 - byte];
        const int index = match("tile_bound", bound);
        if (index < 0 || index > tile)
            throw std::runtime_error("tile bound returned " + std::to_string(index) + " for tile " +
                                     std::to_string(tile));
    }
    std::cout << "jackpot_audit_equal=true hard_index=" << hard_index << '\n';
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc > 1 && std::strcmp(argv[1], "--compact-batch-check") == 0) {
            audit_compact_batch(audit_shape(argc, argv));
            return 0;
        }
        if (argc > 1 && std::strcmp(argv[1], "--compact-reload") == 0) {
            audit_compact_reload(audit_shape(argc, argv));
            return 0;
        }
        const bool jackpot_only = argc > 1 && std::strcmp(argv[1], "jackpot") == 0;
        std::vector<std::uint64_t> host_words;
        std::vector<std::uint64_t> device_words;
        std::cout << std::setprecision(8);
        double prepare_seconds = 0;
        double compute_seconds = 0;
        if (jackpot_only) {
            std::cout << "bench=jackpot_only\n";
        } else {
            auto started = std::chrono::steady_clock::now();
            auto sink = run_sample(Path::host_fused, host_words, prepare_seconds, compute_seconds);
            double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
            std::cout << "path=host_fused sample=0 seconds=" << seconds
                      << " prepare_seconds=" << prepare_seconds
                      << " compute_seconds=" << compute_seconds
                      << " attempts=64 sink=" << sink << '\n';
            prepare_seconds = 0;
            compute_seconds = 0;
            started = std::chrono::steady_clock::now();
            sink = run_sample(Path::device_fused, device_words, prepare_seconds, compute_seconds);
            seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
            std::cout << "path=device_fused sample=0 seconds=" << seconds
                      << " prepare_seconds=" << prepare_seconds
                      << " compute_seconds=" << compute_seconds
                      << " attempts=64 sink=" << sink << '\n';
            if (host_words != device_words) {
                for (std::size_t index = 0; index < host_words.size(); ++index) {
                    if (host_words[index] != device_words[index])
                        throw std::runtime_error("device-fused transcript differs at attempt " +
                                                 std::to_string(index));
                }
                throw std::runtime_error("device-fused transcript differs");
            }
            std::cout << "transcript_digest_equal=true\n";
        }
        audit_attempt0();
        for (int sample = 0; sample < 3; ++sample) {
            prepare_seconds = 0;
            compute_seconds = 0;
            const auto started = std::chrono::steady_clock::now();
            const auto sink = run_sample(Path::device_jackpot, device_words, prepare_seconds, compute_seconds);
            const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
            std::cout << "path=device_jackpot sample=" << sample << " seconds=" << seconds
                      << " prepare_seconds=" << prepare_seconds
                      << " compute_seconds=" << compute_seconds
                      << " attempts=64 sink=" << sink << '\n';
        }
        std::cout << "gpu_execution_observed=true live_pool=false\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
