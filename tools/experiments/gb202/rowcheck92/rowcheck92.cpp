// SPDX-License-Identifier: MIT
#include "noise_fuse.cuh"

#include <cuda_runtime.h>

#include <array>
#include <utility>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <exception>
#include <stdexcept>
#include <string>
#include <vector>

#if !defined(NEURO_ROWARG91) || NEURO_ROWARG91 != 1
#error "rowcheck92.cpp requires NEURO_ROWARG91=1"
#endif

namespace {

constexpr int rowcheck_rows = 1536;
constexpr int rowcheck_inner = 4096;
constexpr int rowcheck_rank = 128;
constexpr int rowcheck_attempts = 64;
constexpr std::size_t rowcheck_row_bytes = static_cast<std::size_t>(rowcheck_inner);
constexpr std::size_t rowcheck_signal_bytes =
    static_cast<std::size_t>(rowcheck_attempts) * rowcheck_row_bytes;
constexpr std::size_t rowcheck_noisy_bytes =
    static_cast<std::size_t>(rowcheck_rows) * static_cast<std::size_t>(rowcheck_inner);
constexpr std::size_t rowcheck_uniform_bytes =
    static_cast<std::size_t>(rowcheck_rows) * static_cast<std::size_t>(rowcheck_rank);
constexpr std::size_t rowcheck_pairs_words = static_cast<std::size_t>(rowcheck_inner) * 2;
constexpr std::size_t rowcheck_pairs_bytes =
    rowcheck_pairs_words * sizeof(std::uint32_t);
constexpr std::size_t rowcheck_pairs_used_bytes = static_cast<std::size_t>(rowcheck_inner) * 2;

constexpr std::uint8_t rowcheck_noisy_poison_ref = 0x5A;
constexpr std::uint8_t rowcheck_noisy_poison_new = 0xA5;
constexpr std::uint8_t rowcheck_uniform_poison_ref = 0x7E;
constexpr std::uint8_t rowcheck_uniform_poison_new = 0x7F;
// The apply kernel reads these bytes as indices before we can inspect them.
constexpr std::uint8_t rowcheck_pairs_poison_ref = 0x3C;
constexpr std::uint8_t rowcheck_pairs_poison_new = 0x43;
static_assert(rowcheck_pairs_poison_ref < rowcheck_rank &&
              rowcheck_pairs_poison_new < rowcheck_rank &&
              rowcheck_pairs_poison_ref != rowcheck_pairs_poison_new);

void check_cuda(cudaError_t status, const char* operation) {
    if (status != cudaSuccess)
        throw std::runtime_error(std::string("ROWCHECK92: ") + operation + ": " +
                                 cudaGetErrorString(status));
}

class DeviceBuffer {
public:
    explicit DeviceBuffer(std::size_t bytes) {
        check_cuda(cudaMalloc(&pointer_, bytes), "cudaMalloc");
    }

    ~DeviceBuffer() {
        if (pointer_) (void)cudaFree(pointer_);
    }

    // A failed CUDA call can report an earlier asynchronous error. Never
    // retry a free whose outcome is unknown during exception unwinding.
    void release() {
        check_cuda(cudaFree(std::exchange(pointer_, nullptr)), "cudaFree");
    }

    DeviceBuffer(const DeviceBuffer&) = delete;
    DeviceBuffer& operator=(const DeviceBuffer&) = delete;

    template<class T>
    T* typed() const noexcept {
        return static_cast<T*>(pointer_);
    }

private:
    void* pointer_ = nullptr;
};

class StreamDrain {
public:
    explicit StreamDrain(cudaStream_t stream) noexcept : stream_(stream) {}

    ~StreamDrain() {
        if (std::uncaught_exceptions() != 0) (void)cudaStreamSynchronize(stream_);
    }

private:
    cudaStream_t stream_;
};

void fill_synthetic_row(std::vector<std::int8_t>& row, int attempt) {
    for (int i = 0; i < rowcheck_inner; ++i) {
        const std::uint32_t value =
            static_cast<std::uint32_t>(i) * 37u +
            static_cast<std::uint32_t>(i / 32) * 13u +
            static_cast<std::uint32_t>(i / 256) * 7u +
            static_cast<std::uint32_t>(attempt) * 101u;
        row[static_cast<std::size_t>(i)] = static_cast<std::int8_t>(value & 0xFFu);
    }
}

int changed_row_for_attempt(int attempt) {
    // Attempts 7, 16, 32, 48 and 63 change logical row 7. The later records
    // replace its slot; earlier slots remain in signal but leave the map.
    if (attempt == 16 || attempt == 32 || attempt == 48 || attempt == 63) return 7;
    if (attempt == 62) return rowcheck_rows - 1;
    return attempt;
}

void check_generated_map(const CompactRows& map, int attempt, int changed_row) {
    if (changed_row < 0 || changed_row >= rowcheck_rows ||
        map.slot[changed_row] != static_cast<std::uint8_t>(attempt + 1))
        throw std::runtime_error("ROWCHECK92: generated map does not map the changed row to attempt+1");
    std::uint64_t used = 0;
    for (int row = 0; row < rowcheck_rows; ++row) {
        const int slot = map.slot[static_cast<std::size_t>(row)];
        if (!slot) continue;
        if (slot > attempt + 1)
            throw std::runtime_error("ROWCHECK92: generated map contains a future slot");
        const std::uint64_t bit = std::uint64_t{1} << (slot - 1);
        if (used & bit)
            throw std::runtime_error("ROWCHECK92: generated map contains a duplicate nonzero slot");
        used |= bit;
    }
}

void check_equal(const void* left, const void* right, std::size_t bytes,
                 const char* what, int attempt) {
    if (std::memcmp(left, right, bytes) != 0)
        throw std::runtime_error("ROWCHECK92: " + std::string(what) +
                                 " differs at attempt " + std::to_string(attempt));
}

void check_not_left_at_poison(const std::vector<std::int8_t>& bytes, std::size_t used,
                              std::uint8_t poison, const char* what, int attempt) {
    for (std::size_t i = 0; i < used; ++i)
        if (static_cast<std::uint8_t>(bytes[i]) != poison) return;
    throw std::runtime_error("ROWCHECK92: " + std::string(what) +
                             " remained entirely at its poison value at attempt " +
                             std::to_string(attempt));
}

void check_indices(const std::vector<std::int8_t>& pairs, int attempt) {
    for (std::size_t i = 0; i < pairs.size(); i += 2) {
        const auto a = static_cast<std::uint8_t>(pairs[i]);
        const auto b = static_cast<std::uint8_t>(pairs[i + 1]);
        if (a >= rowcheck_rank || b >= rowcheck_rank || a == b)
            throw std::runtime_error("ROWCHECK92: invalid pair at column " +
                                     std::to_string(i / 2) + " of attempt " +
                                     std::to_string(attempt));
    }
}

// Use distinct host sentinels for the two paths and refresh them every
// iteration. Missed downloads must not compare equal to stale host data.
void reset_downloads(std::vector<std::int8_t>& ref, std::vector<std::int8_t>& other) {
    std::memset(ref.data(), 0xE0, ref.size());
    std::memset(other.data(), 0xE1, other.size());
}

}  // namespace

void check_rowarg92(cudaStream_t stream) {
    if (!stream) throw std::invalid_argument("ROWCHECK92 requires a non-null CUDA stream");

    DeviceBuffer signal_ref(rowcheck_signal_bytes);
    DeviceBuffer signal_new(rowcheck_signal_bytes);
    DeviceBuffer noisy_ref(rowcheck_noisy_bytes);
    DeviceBuffer noisy_new(rowcheck_noisy_bytes);
    DeviceBuffer uniform_ref(rowcheck_uniform_bytes);
    DeviceBuffer uniform_new(rowcheck_uniform_bytes);
    DeviceBuffer pairs_ref(rowcheck_pairs_bytes);
    DeviceBuffer pairs_new(rowcheck_pairs_bytes);

    std::vector<std::int8_t> cpu_signal(rowcheck_signal_bytes);
    std::vector<std::int8_t> current_row(rowcheck_row_bytes);
    std::vector<std::int8_t> host_signal_ref(rowcheck_signal_bytes);
    std::vector<std::int8_t> host_signal_new(rowcheck_signal_bytes);
    std::vector<std::int8_t> host_noisy_ref(rowcheck_noisy_bytes);
    std::vector<std::int8_t> host_noisy_new(rowcheck_noisy_bytes);
    std::vector<std::int8_t> host_uniform_ref(rowcheck_uniform_bytes);
    std::vector<std::int8_t> host_uniform_new(rowcheck_uniform_bytes);
    std::vector<std::int8_t> host_pairs_ref(rowcheck_pairs_used_bytes);
    std::vector<std::int8_t> host_pairs_new(rowcheck_pairs_used_bytes);

    std::array<std::uint8_t, 32> key{};
    std::array<std::uint8_t, 32> label{};
    for (int i = 0; i < 32; ++i) {
        key[static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((i * 29 + 7) ^ 0xA5);
        label[static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((i * 17 + 13) ^ 0x5C);
    }

    std::array<int, rowcheck_attempts> history_rows{};
    history_rows[0] = 0;

    StreamDrain drain{stream};

    // Every future byte must change on its first upload, even where an
    // ordinary constant sentinel would happen to equal the expected byte.
    for (int attempt = 1; attempt < rowcheck_attempts; ++attempt) {
        fill_synthetic_row(current_row, attempt);
        for (std::size_t i = 0; i < rowcheck_row_bytes; ++i)
            cpu_signal[attempt * rowcheck_row_bytes + i] =
                static_cast<std::int8_t>(-1 - static_cast<int>(current_row[i]));
    }
    fill_synthetic_row(current_row, 0);
    std::memcpy(cpu_signal.data(), current_row.data(), rowcheck_row_bytes);
    check_cuda(cudaMemcpyAsync(signal_ref.typed<std::int8_t>(), cpu_signal.data(),
                               rowcheck_signal_bytes, cudaMemcpyHostToDevice, stream),
               "initialize reference signal");
    check_cuda(cudaMemcpyAsync(signal_new.typed<std::int8_t>(), cpu_signal.data(),
                               rowcheck_signal_bytes, cudaMemcpyHostToDevice, stream),
               "initialize rowarg signal");
    check_cuda(cudaStreamSynchronize(stream), "synchronize initial signals");

    for (int attempt = 1; attempt < rowcheck_attempts; ++attempt) {
        const int changed_row = changed_row_for_attempt(attempt);
        history_rows[static_cast<std::size_t>(attempt)] = changed_row;
        CompactRows map{};
        for (int slot = 0; slot <= attempt; ++slot)
            map.slot[static_cast<std::size_t>(history_rows[static_cast<std::size_t>(slot)])] =
                static_cast<std::uint8_t>(slot + 1);
        check_generated_map(map, attempt, changed_row);

        // The same logical row can recur, but its data is distinct per attempt.
        fill_synthetic_row(current_row, attempt);
        std::memcpy(cpu_signal.data() +
                        static_cast<std::size_t>(attempt) * rowcheck_row_bytes,
                    current_row.data(), rowcheck_row_bytes);

        check_cuda(cudaMemsetAsync(noisy_ref.typed<std::int8_t>(),
                                   static_cast<int>(rowcheck_noisy_poison_ref),
                                   rowcheck_noisy_bytes, stream),
                   "poison reference noisy");
        check_cuda(cudaMemsetAsync(noisy_new.typed<std::int8_t>(),
                                   static_cast<int>(rowcheck_noisy_poison_new),
                                   rowcheck_noisy_bytes, stream),
                   "poison rowarg noisy");
        check_cuda(cudaMemsetAsync(uniform_ref.typed<std::int8_t>(),
                                   static_cast<int>(rowcheck_uniform_poison_ref),
                                   rowcheck_uniform_bytes, stream),
                   "poison reference uniform");
        check_cuda(cudaMemsetAsync(uniform_new.typed<std::int8_t>(),
                                   static_cast<int>(rowcheck_uniform_poison_new),
                                   rowcheck_uniform_bytes, stream),
                   "poison rowarg uniform");
        check_cuda(cudaMemsetAsync(pairs_ref.typed<std::int8_t>(),
                                   static_cast<int>(rowcheck_pairs_poison_ref),
                                   rowcheck_pairs_bytes, stream),
                   "poison reference pairs");
        check_cuda(cudaMemsetAsync(pairs_new.typed<std::int8_t>(),
                                   static_cast<int>(rowcheck_pairs_poison_new),
                                   rowcheck_pairs_bytes, stream),
                   "poison rowarg pairs");

        check_cuda(cudaMemcpyAsync(
                       signal_ref.typed<std::int8_t>() +
                           static_cast<std::size_t>(attempt) * rowcheck_row_bytes,
                       current_row.data(), rowcheck_row_bytes, cudaMemcpyHostToDevice, stream),
                   "upload reference changed row");

        check_cuda(launch_fuse_noisy_a(
                       signal_ref.typed<std::int8_t>(), key.data(), label.data(),
                       rowcheck_rows, rowcheck_inner, rowcheck_rank,
                       pairs_ref.typed<std::uint32_t>(), uniform_ref.typed<std::int8_t>(),
                       noisy_ref.typed<std::int8_t>(), stream, &map, true, nullptr),
                   "launch_fuse_noisy_a");
        check_cuda(launch_fuse_noisy_a_rowarg(
                       signal_new.typed<std::int8_t>(), key.data(), label.data(),
                       rowcheck_rows, rowcheck_inner, rowcheck_rank,
                       pairs_new.typed<std::uint32_t>(), uniform_new.typed<std::int8_t>(),
                       noisy_new.typed<std::int8_t>(), stream, &map, current_row.data(),
                       rowcheck_row_bytes, attempt, changed_row),
                   "launch_fuse_noisy_a_rowarg");

        reset_downloads(host_signal_ref, host_signal_new);
        reset_downloads(host_noisy_ref, host_noisy_new);
        reset_downloads(host_uniform_ref, host_uniform_new);
        reset_downloads(host_pairs_ref, host_pairs_new);
        check_cuda(cudaMemcpyAsync(host_signal_ref.data(), signal_ref.typed<std::int8_t>(),
                                   rowcheck_signal_bytes, cudaMemcpyDeviceToHost, stream),
                   "download reference signal");
        check_cuda(cudaMemcpyAsync(host_signal_new.data(), signal_new.typed<std::int8_t>(),
                                   rowcheck_signal_bytes, cudaMemcpyDeviceToHost, stream),
                   "download rowarg signal");
        check_cuda(cudaMemcpyAsync(host_noisy_ref.data(), noisy_ref.typed<std::int8_t>(),
                                   rowcheck_noisy_bytes, cudaMemcpyDeviceToHost, stream),
                   "download reference noisy");
        check_cuda(cudaMemcpyAsync(host_noisy_new.data(), noisy_new.typed<std::int8_t>(),
                                   rowcheck_noisy_bytes, cudaMemcpyDeviceToHost, stream),
                   "download rowarg noisy");
        check_cuda(cudaMemcpyAsync(host_uniform_ref.data(), uniform_ref.typed<std::int8_t>(),
                                   rowcheck_uniform_bytes, cudaMemcpyDeviceToHost, stream),
                   "download reference uniform");
        check_cuda(cudaMemcpyAsync(host_uniform_new.data(), uniform_new.typed<std::int8_t>(),
                                   rowcheck_uniform_bytes, cudaMemcpyDeviceToHost, stream),
                   "download rowarg uniform");
        check_cuda(cudaMemcpyAsync(host_pairs_ref.data(), pairs_ref.typed<std::int8_t>(),
                                   rowcheck_pairs_used_bytes, cudaMemcpyDeviceToHost, stream),
                   "download reference pairs");
        check_cuda(cudaMemcpyAsync(host_pairs_new.data(), pairs_new.typed<std::int8_t>(),
                                   rowcheck_pairs_used_bytes, cudaMemcpyDeviceToHost, stream),
                   "download rowarg pairs");
        check_cuda(cudaStreamSynchronize(stream), "synchronize verification step");

        check_equal(host_signal_ref.data(), cpu_signal.data(), rowcheck_signal_bytes,
                    "reference signal vs CPU reference", attempt);
        check_equal(host_signal_new.data(), cpu_signal.data(), rowcheck_signal_bytes,
                    "rowarg signal vs CPU reference", attempt);

        check_not_left_at_poison(host_noisy_ref, rowcheck_noisy_bytes,
                                 rowcheck_noisy_poison_ref, "reference packed noisy A", attempt);
        check_not_left_at_poison(host_noisy_new, rowcheck_noisy_bytes,
                                 rowcheck_noisy_poison_new, "rowarg packed noisy A", attempt);
        check_equal(host_noisy_ref.data(), host_noisy_new.data(), rowcheck_noisy_bytes,
                    "packed noisy A", attempt);

        for (const auto sample : host_uniform_ref)
            if (sample < -16 || sample > 47)
                throw std::runtime_error("ROWCHECK92: invalid uniform at attempt " +
                                         std::to_string(attempt));
        check_equal(host_uniform_ref.data(), host_uniform_new.data(), rowcheck_uniform_bytes,
                    "uniform", attempt);

        check_indices(host_pairs_ref, attempt);
        check_equal(host_pairs_ref.data(), host_pairs_new.data(), rowcheck_pairs_used_bytes,
                    "used pairs", attempt);
    }

    // Final synchronization succeeded. Check cleanup on the normal path.
    for (auto* buffer : {&pairs_new, &pairs_ref, &uniform_new, &uniform_ref,
                         &noisy_new, &noisy_ref, &signal_new, &signal_ref})
        buffer->release();
}
