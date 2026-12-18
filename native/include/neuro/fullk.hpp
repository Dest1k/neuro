#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <vector>

namespace neuro::fullk {

inline constexpr int inner = 4096;
inline constexpr int rank = 128;
inline constexpr int milestones = inner / rank;
inline constexpr int hash_rows = 8;
inline constexpr int hash_cols = 16;
// Preserve the original rectangular profile. Each larger field commits
// to one A and one contiguous Bt, with only the listed dimensions enabled.
inline constexpr int max_dimension = 1024;

struct Shape { int rows; int cols; };

inline constexpr bool gb202geo1_extent(std::uint64_t rows, std::uint64_t cols) noexcept {
#ifdef NEURO_GB202GEO1
    return rows == 1536 && cols == 6016;
#else
    (void)rows;
    (void)cols;
    return false;
#endif
}

// Check serialized dimensions at their original width before narrowing.
inline constexpr bool supported_extent(std::uint64_t rows, std::uint64_t cols) noexcept {
    return (rows > 0 && rows <= max_dimension && cols > 0 && cols <= max_dimension) ||
           (rows == 1024 && (cols == 2048 || cols == 4096 || cols == 8192 || cols == 16384)) ||
           (rows == 1536 && cols == 5120) || gb202geo1_extent(rows, cols) ||
           (cols == 8192 && (rows == 2048 || rows == 4096 || rows == 8192));
}

inline constexpr bool valid_shape(Shape shape) noexcept {
    return supported_extent(shape.rows, shape.cols) &&
           shape.rows % 16 == 0 && shape.cols % 16 == 0;
}

inline constexpr bool valid_panel_dimensions(std::uint64_t rows, std::uint64_t cols) noexcept {
    return supported_extent(rows, cols) && rows % 128 == 0 && cols % 128 == 0;
}

inline constexpr bool valid_panel(Shape shape) noexcept {
    return valid_panel_dimensions(shape.rows, shape.cols);
}

inline constexpr bool compact_panel(Shape shape) noexcept {
    return (shape.rows == 1536 && shape.cols == 5120) || gb202geo1_extent(shape.rows, shape.cols);
}

inline constexpr bool batch_panel(Shape shape) noexcept {
    return (shape.rows == 1024 && shape.cols == 8192) || compact_panel(shape);
}

inline void validate_shape(Shape shape) {
    if (!valid_shape(shape)) {
#ifdef NEURO_GB202GEO1
        throw std::invalid_argument("expected a standard panel or the experimental 1536x6016 GB202 panel");
#else
        throw std::invalid_argument("expected multiples of 16 in [16,1024], 1024 rows with 2048, 4096, "
                                    "8192 or 16384 columns, 1536 rows with 5120 columns, "
                                    "or 2048, 4096 or 8192 rows with 8192 columns");
#endif
    }
}

inline std::size_t tile_count(Shape shape) {
    validate_shape(shape);
    return std::size_t(shape.rows / hash_rows) * (shape.cols / hash_cols);
}

inline std::size_t transcript_words(Shape shape) {
    return std::size_t(milestones) * tile_count(shape);
}

enum class Pattern : int {
    zeros = 0, mixed_signed = 1, int7_edges = 2, int8_edges = 3,
    milestone_edges = 4, coordinate_mix = 5
};

struct Input {
    Shape shape;
    std::vector<std::int8_t> a;  // row-major [rows][4096]
    std::vector<std::int8_t> bt; // row-major [cols][4096]: B is transposed
    // Zero uploads Bt on every CUDA call. A nonzero stamp promises these bytes
    // match the last input that carried the same stamp. CPU oracles ignore it.
    std::uint64_t bt_resident_stamp = 0;
    // When set, the CUDA callback builds noisy A from signal_a and ignores `a`.
    // CPU oracles still read `a`. signal_a is the full matrix, one changed row
    // of 4096 bytes, or empty when signal_stamp is nonzero and the process
    // cache still holds that attempt. signal_stamp 0 always uploads the whole
    // signal. bt may be empty when bt_resident_stamp is nonzero; the callback
    // then reads the process Bt cache if the device no longer has that stamp.
    // A one-row upload at attempt zero denotes an otherwise zero matrix.
    bool device_fuse_a = false;
    std::vector<std::int8_t> signal_a;
    std::array<std::uint8_t, 32> a_noise_seed{};
    std::array<std::uint8_t, 32> a_noise_label{};
    std::uint64_t signal_stamp = 0;
    std::uint32_t signal_attempt = 0;
    int changed_row = -1;
    // When set, the CUDA callback scans the resident transcript and keeps the
    // full download for a hit only. jackpot_bound is the already scaled target.
    // CPU oracles ignore the flag and leave the result fields below default.
    bool device_jackpot = false;
    std::array<std::uint8_t, 32> jackpot_bound{};
    // Compact zero-B only. Entries in attempt order describe all writes
    // since this seed started with a zero signal. Last write wins.
    // Empty retains ordinary dense signal handling for general callers.
    std::vector<int> signal_rows;
};

// Exact milestone column for one device-selected tile. Keep its absolute
// coordinates and grid with the words, distinct from a dense transcript.
struct WinnerTranscript {
    Shape shape;
    int row;
    int col;
    std::array<std::uint32_t, milestones> words;
};

struct Result {
    // milestone-major, then tile row, then tile column. Each word is the XOR
    // of the uint32 bit representations of 8x16 cumulative INT32 values.
    // Empty on a device miss and when winner is returned instead.
    std::vector<std::uint32_t> transcript;
    std::vector<std::int32_t> final_c; // row-major [rows][cols]
    // Set only by the CUDA callback when device_jackpot was requested.
    // row/col are the 8x16 anchor of the first meeting tile, or -1 on a miss.
    bool jackpot_evaluated = false;
    bool jackpot_hit = false;
    int jackpot_row = -1;
    int jackpot_col = -1;
    std::optional<WinnerTranscript> winner;
};

// Fixture data only, not Pearl matrix/noise generation or a cryptographic hash.
Input make_input(Shape shape, Pattern pattern, std::uint32_t seed = 0);

// Independent dense scalar oracle, using INT64 intermediates. It does not use
// GPU fragment coordinates, packing, warp reductions, or candidate output.
Result reference(const Input& input);

// CPU emulation of the full warp/register calculation, implemented separately.
// Its successful execution is not evidence that a CUDA kernel ran.
Result emulate_warp(const Input& input);

} // namespace neuro::fullk
