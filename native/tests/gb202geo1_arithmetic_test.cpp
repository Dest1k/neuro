// SPDX-License-Identifier: MIT
#include "neuro/fullk.hpp"
#include "neuro/pearl_input.hpp"
#include "case33_gemm_xor.hpp"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
namespace fullk = neuro::fullk;

constexpr fullk::Shape geometry{1536, 6016};
constexpr fullk::Shape baseline{1536, 5120};
static_assert(fullk::valid_panel(geometry) && fullk::compact_panel(geometry));
static_assert(geometry.rows / fullk::hash_rows * (geometry.cols / fullk::hash_cols) == 72192);
static_assert(geometry.rows / fullk::hash_rows * (geometry.cols / fullk::hash_cols) *
              fullk::milestones == 2310144);

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

std::size_t buffer_bytes(fullk::Shape shape, bool sparse) {
    const auto a = std::size_t(shape.rows) * fullk::inner;
    const auto bt = std::size_t(shape.cols) * fullk::inner;
    const auto signal = sparse ? std::size_t(neuro::pearl::max_attempts) * fullk::inner : a;
    const auto uniform = std::size_t(shape.rows) * fullk::rank;
    constexpr auto pairs = std::size_t(fullk::inner) * 2 * sizeof(std::uint32_t);
    const auto transcript = std::size_t(shape.rows / fullk::hash_rows) *
                            (shape.cols / fullk::hash_cols) * fullk::milestones * sizeof(std::uint32_t);
    const auto indices = std::size_t(sparse ? 32 : 8) * sizeof(unsigned);
    return a + bt + signal + uniform + pairs + transcript + indices;
}

void check_memory() {
    const auto current = buffer_bytes(baseline, true);
    const auto candidate = buffer_bytes(geometry, true);
    require(current == 35618944 && candidate == 40665216 && candidate - current == 5046272,
            "incorrect explicit CUDA buffer accounting");
    constexpr fullk::Shape two_waves{3072, 6016};
    const auto estimate = buffer_bytes(two_waves, false);
    require(estimate == 68714528, "incorrect dense 3072x6016 estimate");
    std::cout << "{\"stage\":\"memory\",\"baseline_bytes\":" << current
              << ",\"candidate_bytes\":" << candidate << ",\"delta_bytes\":" << candidate - current
              << ",\"dense_3072x6016_estimate_bytes\":" << estimate << "}\n";
}

void check_arithmetic() {
    const auto input = fullk::make_input(geometry, fullk::Pattern::coordinate_mix, 0x12345678u);
    const auto expected = fullk::reference(input);
    const auto emulated = fullk::emulate_warp(input);
    const auto tiles = fullk::tile_count(geometry);
    std::vector<std::uint8_t> visited(tiles, 0);
    for (int block_row = 0; block_row < geometry.rows; block_row += 128) {
        const std::vector<std::int8_t> a(input.a.begin() + std::size_t(block_row) * fullk::inner,
                                         input.a.begin() + std::size_t(block_row + 128) * fullk::inner);
        for (int block_col = 0; block_col < geometry.cols; block_col += 128) {
            const std::vector<std::int8_t> bt(input.bt.begin() + std::size_t(block_col) * fullk::inner,
                                              input.bt.begin() + std::size_t(block_col + 128) * fullk::inner);
            Case33GemmXor upstream;
            upstream.set_isa(Case33Isa::Scalar);
            upstream.set_int8_mode(Case32Int8Mode::ExactS8S8);
            upstream.set_prepack_mode(Case33PrepackMode::Separate);
            if (!upstream.init(128, 128, fullk::inner, a.data(), bt.data()))
                throw std::runtime_error(std::string("pinned scalar upstream rejected a 128x128 panel: ") +
                                         upstream.simd_error());
            if (upstream.isa_used() != Case33Isa::Scalar || upstream.fast_u8s8_active())
                throw std::runtime_error("pinned scalar upstream selected another arithmetic path");
            upstream.run();
            const auto& donor = upstream.tile_xor();
            constexpr int panel_tiles = 128 * 128 / (fullk::hash_rows * fullk::hash_cols);
            require(donor.size() == std::size_t(fullk::milestones) * panel_tiles,
                    "scalar panel transcript dimensions differ");
            for (int local = 0; local < panel_tiles; ++local) {
                const auto tile = std::size_t(block_row / fullk::hash_rows + local / 8) *
                                      (geometry.cols / fullk::hash_cols) +
                                  block_col / fullk::hash_cols + local % 8;
                require(++visited[tile] == 1, "tile was visited more than once");
                for (int milestone = 0; milestone < fullk::milestones; ++milestone) {
                    const auto index = std::size_t(milestone) * tiles + tile;
                    require(expected.transcript[index] == donor[std::size_t(milestone) * panel_tiles + local] &&
                                emulated.transcript[index] == donor[std::size_t(milestone) * panel_tiles + local],
                            "transcript mismatch at milestone " + std::to_string(milestone) +
                                ", tile " + std::to_string(tile));
                }
            }
        }
    }
    require(std::all_of(visited.begin(), visited.end(), [](auto count) { return count == 1; }),
            "not every tile was visited exactly once");
    std::size_t tail_cells = 0;
    for (int row = 0; row < geometry.rows; ++row) {
        for (int col = 0; col < geometry.cols; ++col) {
            const auto index = std::size_t(row) * geometry.cols + col;
            require(emulated.final_c[index] == expected.final_c[index],
                    "final C mismatch at row " + std::to_string(row) + ", col " + std::to_string(col));
            if (row >= 1024 || col == geometry.cols - 1) ++tail_cells;
        }
    }
    require(tail_cells == std::size_t(512) * geometry.cols + geometry.rows - 512,
            "last 512 rows or last column were not covered");
    std::cout << "{\"stage\":\"arithmetic\",\"tiles_once\":" << tiles
              << ",\"transcript_words_per_path\":" << expected.transcript.size()
              << ",\"final_cells\":" << expected.final_c.size()
              << ",\"last_512_rows_and_last_column_cells\":" << tail_cells
              << ",\"gpu_execution_observed\":false}\n";
}

} // namespace

int main(int argc, char** argv) {
    try {
        require(argc <= 2, "usage: neuro_gb202geo1_arithmetic_test [memory|arithmetic]");
        const std::string stage = argc == 2 ? argv[1] : "";
        require(stage.empty() || stage == "memory" || stage == "arithmetic", "unknown test stage");
        if (stage.empty() || stage == "memory") check_memory();
        if (stage.empty() || stage == "arithmetic") check_arithmetic();
        std::cout << "{\"stage\":\"complete\",\"experimental_geometry\":\"1536x6016\"}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "gb202geo1_arithmetic_test: " << error.what() << '\n';
        return 1;
    }
}
