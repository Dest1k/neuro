// SPDX-License-Identifier: MIT
#include "neuro/mining_cuda.hpp"
#include "neuro/attempt_profile.hpp"
#include "neuro/mining_job.hpp"
#include "neuro/compute_suspend.hpp"
#include "neuro/fullk_cuda.cuh"
#include "neuro/pearl_input.hpp"
#include "compact_layout.cuh"
#include "jackpot.cuh"
#include "noise_fuse.cuh"

#include <cuda_runtime.h>

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <exception>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <string>

namespace neuro::host {
namespace {

void check(cudaError_t result, const char* operation) {
    if (result != cudaSuccess)
        throw std::runtime_error(std::string(operation) + ": " + cudaGetErrorString(result));
}

// One resident shape for this process. Attempts of the same shape reuse the
// stream and device buffers; a different shape or device releases them first.
// The allocation is intentionally not freed at shutdown: a static destructor
// would call into the CUDA runtime while it is already tearing down.
struct Resident {
    int device = -1;
    int rows = 0;
    int cols = 0;
    bool sparse = false;
    cudaStream_t stream = nullptr;
    std::int8_t* a = nullptr;
    std::int8_t* bt = nullptr;
    std::int8_t* signal = nullptr;
    std::int8_t* uniform = nullptr;
    std::uint32_t* pairs = nullptr;
    std::uint32_t* transcript = nullptr;
    std::int32_t* final_c = nullptr;
    unsigned* jackpot = nullptr;
    std::int8_t* staging = nullptr;
    std::uint64_t bt_stamp = 0;
    std::uint64_t signal_stamp = 0;
    std::uint32_t signal_attempt = 0;
};

cudaError_t release(Resident& item) noexcept {
    // Attempt every cleanup step, but never acknowledge a reclaim if any
    // individual CUDA call (including an earlier async failure) failed.
    cudaError_t first = cudaSuccess;
    auto record = [&](cudaError_t status) {
        if (first == cudaSuccess) first = status;
    };
    if (item.a) record(cudaFree(item.a));
    if (item.bt) record(cudaFree(item.bt));
    if (item.signal) record(cudaFree(item.signal));
    if (item.uniform) record(cudaFree(item.uniform));
    if (item.pairs) record(cudaFree(item.pairs));
    if (item.transcript) record(cudaFree(item.transcript));
    if (item.final_c) record(cudaFree(item.final_c));
    if (item.jackpot) record(cudaFree(item.jackpot));
    if (item.staging) record(cudaFreeHost(item.staging));
    if (item.stream) record(cudaStreamDestroy(item.stream));
    item = {};
    return first;
}

// Drop the matrices and keep the stream. The next ensure_resident for this
// device allocates again. Used when inference needs the memory back.
void release_memory(Resident& item) noexcept {
    if (item.device >= 0) cudaSetDevice(item.device);
    if (item.a) cudaFree(item.a);
    if (item.bt) cudaFree(item.bt);
    if (item.signal) cudaFree(item.signal);
    if (item.uniform) cudaFree(item.uniform);
    if (item.transcript) cudaFree(item.transcript);
    if (item.final_c) cudaFree(item.final_c);
    if (item.pairs) cudaFree(item.pairs);
    if (item.jackpot) cudaFree(item.jackpot);
    if (item.staging) cudaFreeHost(item.staging);
    item.a = nullptr;
    item.bt = nullptr;
    item.signal = nullptr;
    item.uniform = nullptr;
    item.pairs = nullptr;
    item.transcript = nullptr;
    item.final_c = nullptr;
    item.jackpot = nullptr;
    item.staging = nullptr;
    item.bt_stamp = 0;
    item.signal_stamp = 0;
    item.signal_attempt = 0;
    item.rows = 0;
    item.cols = 0;
}

struct Cache {
    std::mutex mutex;
    Resident resident;
    int checked_device = -1;
};

Cache& cache() {
    static auto* instance = new Cache();
    return *instance;
}

void ensure_resident(Resident& item, int device, const fullk::Shape& shape,
                     std::size_t a_count, std::size_t bt_count,
                     std::size_t transcript_count, std::size_t final_count, bool sparse) {
    static_assert(pearl::max_attempts == 64);
    if (sparse && !fullk::compact_panel(shape))
        throw std::invalid_argument("unsupported packed signal shape");
    const auto signal_bytes = sparse ? pearl::max_attempts * fullk::inner : a_count;
    if (item.device == device && item.rows == shape.rows && item.cols == shape.cols && item.sparse == sparse && item.a &&
        item.signal && item.uniform && item.pairs && item.transcript && item.jackpot)
        return;
    if (item.device != device || item.stream == nullptr) {
        check(release(item), "release old CUDA buffers");
        check(cudaStreamCreateWithFlags(&item.stream, cudaStreamNonBlocking),
              "cudaStreamCreateWithFlags");
        item.device = device;
    } else {
        release_memory(item);
    }
    const bool matrices = cudaMalloc(reinterpret_cast<void**>(&item.a), a_count) == cudaSuccess
        && cudaMalloc(reinterpret_cast<void**>(&item.bt), bt_count) == cudaSuccess
        && cudaMalloc(reinterpret_cast<void**>(&item.signal), signal_bytes) == cudaSuccess
        && cudaMalloc(reinterpret_cast<void**>(&item.uniform),
                      static_cast<std::size_t>(shape.rows) * fullk::rank) == cudaSuccess
        && cudaMalloc(reinterpret_cast<void**>(&item.pairs),
                      static_cast<std::size_t>(fullk::inner) * 2 * sizeof(std::uint32_t)) == cudaSuccess
        && cudaMalloc(reinterpret_cast<void**>(&item.transcript),
                      transcript_count * sizeof(std::uint32_t)) == cudaSuccess
        && cudaMalloc(reinterpret_cast<void**>(&item.jackpot), batch_capacity(shape) * sizeof(unsigned)) == cudaSuccess
        && (final_count == 0
            || cudaMalloc(reinterpret_cast<void**>(&item.final_c),
                          final_count * sizeof(std::int32_t)) == cudaSuccess);
    if (!matrices) {
        release(item);
        throw std::runtime_error("cudaMalloc: device buffer for the mining callback was not allocated");
    }
    item.device = device;
    item.sparse = sparse;
    item.rows = shape.rows;
    item.cols = shape.cols;
}

// Declare after every host buffer used by asynchronous transfers. An
// exception between enqueue and the normal synchronization must not release
// the storage or the ComputeLease while CUDA can still be accessing it.
struct DrainOnError {
    cudaStream_t stream;
    ~DrainOnError() {
        if (std::uncaught_exceptions()) cudaStreamSynchronize(stream);
    }
};

// Construct before creating the first handle so partial allocation failures
// are cleaned up too. Keep this on the worker stack, outside the resident
// cache, so samples never span a context reclaim or a device change.
class SampleEvents {
    cudaStream_t stream;
    cudaEvent_t marks[6]{};

    cudaError_t release_all() noexcept {
        cudaError_t first = cudaSuccess;
        for (auto& mark : marks) {
            if (!mark) continue;
            const auto status = cudaEventDestroy(mark);
            mark = nullptr;
            if (first == cudaSuccess) first = status;
        }
        return first;
    }

    double elapsed_us(int end) const {
        float ms = 0;
        check(cudaEventElapsedTime(&ms, marks[end - 1], marks[end]), "measure CUDA attempt interval");
        return static_cast<double>(ms) * 1000.0;
    }

public:
    explicit SampleEvents(cudaStream_t s) : stream(s) {}
    SampleEvents(const SampleEvents&) = delete;
    SampleEvents& operator=(const SampleEvents&) = delete;
    ~SampleEvents() { release_all(); }

    void start() {
        for (auto& mark : marks) {
            cudaEvent_t created = nullptr;
            check(cudaEventCreate(&created), "create CUDA attempt event");
            mark = created;
        }
        record(0);
    }

    void record(int index) {
        check(cudaEventRecord(marks[index], stream), "record CUDA attempt event");
    }

    // Called only after the normal index (miss) or milestone (hit) sync.
    void finish(CudaSample& out, bool hit) {
        const CudaSample measured{elapsed_us(1), elapsed_us(2), elapsed_us(3),
                                  elapsed_us(4), hit ? elapsed_us(5) : 0.0};
        check(release_all(), "destroy CUDA attempt events");
        out = measured;
    }
};

// winner is already allocated. The caller has the CUDA mutex and has set the device.
int read_jackpot_index(Resident& resident, int tiles, const std::uint8_t seed[32],
                       const std::uint8_t bound[32], SampleEvents* events = nullptr,
                       HostSubmission* issue = nullptr, void* pinned_index = nullptr) {
    unsigned index = 0xffffffffu;
    void* const index_destination = pinned_index ? pinned_index : &index;
    if (issue) issue->mark(HostSubmission::scan);
    DrainOnError drain{resident.stream};
    check(cudaMemsetAsync(resident.jackpot, 0xff, sizeof(unsigned), resident.stream),
          "clear jackpot index");
    check(launch_jackpot_scan(resident.transcript, tiles, seed, bound, resident.jackpot, resident.stream),
          "launch jackpot scan");
    if (events) events->record(3);
    if (issue) issue->mark(HostSubmission::copy);
    check(cudaMemcpyAsync(index_destination, resident.jackpot, sizeof(index), cudaMemcpyDeviceToHost,
                          resident.stream),
          "download jackpot index");
    if (issue) issue->mark(HostSubmission::sync);
    if (events) events->record(4);
    check(cudaStreamSynchronize(resident.stream), "complete jackpot scan");
    // Include the host read in sync_index. Never consume a failed transfer.
    if (pinned_index) std::memcpy(&index, pinned_index, sizeof(index));
    if (issue) issue->mark(HostSubmission::done);
    if (index == 0xffffffffu) return -1;
    if (index >= static_cast<unsigned>(tiles))
        throw std::runtime_error("device jackpot index is outside the tile grid");
    return static_cast<int>(index);
}

void release_for_suspend() noexcept {
    std::lock_guard<std::mutex> lock(cache().mutex);
    release_memory(cache().resident);
}

struct RegisterSuspendHook {
    RegisterSuspendHook() { ::neuro::host::set_compute_release_hook(&release_for_suspend); }
};
RegisterSuspendHook register_suspend_hook;

void validate_panel(const fullk::Input& input, int device) {
    fullk::validate_shape(input.shape);
    if (device < 0) throw std::invalid_argument("CUDA device index must be non-negative");
    const auto a_count = static_cast<std::size_t>(input.shape.rows) * fullk::inner;
    const auto bt_count = static_cast<std::size_t>(input.shape.cols) * fullk::inner;
    const auto row_bytes = static_cast<std::size_t>(fullk::inner);
    if (!input.signal_rows.empty()) {
        if (!input.device_fuse_a || !fullk::compact_panel(input.shape) || !input.signal_stamp ||
            input.signal_attempt >= pearl::max_attempts ||
            input.signal_rows.size() != input.signal_attempt + 1 ||
            input.signal_rows.back() != input.changed_row)
            throw std::invalid_argument("invalid compact signal history");
        for (const int row : input.signal_rows)
            if (row < 0 || row >= input.shape.rows)
                throw std::invalid_argument("compact signal row out of range");
    }
    if (input.device_fuse_a) {
        const bool full_signal = input.signal_a.size() == a_count;
        const bool one_row = input.signal_a.size() == row_bytes && input.signal_stamp != 0;
        const bool cached_signal = input.signal_a.empty() && input.signal_stamp != 0;
        const bool full_bt = input.bt.size() == bt_count;
        const bool cached_bt = input.bt.empty() && input.bt_resident_stamp != 0;
        if ((!full_signal && !one_row && !cached_signal) || (!full_bt && !cached_bt))
            throw std::invalid_argument("CUDA backend input lengths do not match the bounded shape");
    } else if (input.bt.size() != bt_count || input.a.size() != a_count) {
        throw std::invalid_argument("CUDA backend input lengths do not match the bounded shape");
    }
}

void select_device(int device) {
    check(cudaSetDevice(device), "cudaSetDevice");
    if (cache().checked_device != device) {
#ifdef _WIN32
        // This worker owns its CUDA device context. Sleep during WDDM waits
        // instead of burning a CPU core while the card completes the panel.
        unsigned flags = 0;
        check(cudaGetDeviceFlags(&flags), "get worker scheduling mode");
        check(cudaSetDeviceFlags((flags & ~cudaDeviceScheduleMask) | cudaDeviceScheduleBlockingSync),
              "set blocking worker waits");
#endif
        cudaDeviceProp properties{};
        check(cudaGetDeviceProperties(&properties, device), "cudaGetDeviceProperties");
        if (properties.major != 12 || properties.minor != 0 || properties.warpSize != 32)
            throw std::runtime_error("The recorded mining CUDA build targets SM120 with 32-thread warps");
        cache().checked_device = device;
    }
}

struct Uploads {
    std::vector<std::int8_t> signal_fallback;
    std::vector<std::int8_t> packed_fallback;
    std::vector<std::int8_t> bt_fallback;
};

// Pack only on a Bt cache miss. Walk consecutive 128-row K64 panels.
// The source can be the row-major copy currently owned by bt_fallback.
void pack_compact_bt(Uploads& uploads, const std::int8_t* src, int rows) {
    std::vector<std::int8_t> packed(static_cast<std::size_t>(rows) * fullk::inner);
    for (int base = 0; base < rows; base += 128) {
        for (int k0 = 0; k0 < fullk::inner; k0 += 64) {
            for (int p = base; p < base + 128; ++p) {
                const auto* row = src + compact::bt_row(p) * fullk::inner;
                for (int k = k0; k < k0 + 64; k += 16)
                    std::memcpy(packed.data() + compact::offset(p, k), row + k, 16);
            }
        }
    }
    uploads.bt_fallback.swap(packed);
}

// Only a device cache miss reaches this host path. Uploads stays alive
// through stream drain in both single and batch execution.
const std::int8_t* prepare_bt_upload(Uploads& uploads, const fullk::Input& input,
                                    bool sparse, std::size_t bt_count) {
    const std::int8_t* src = nullptr;
    if (input.bt.size() == bt_count) {
        src = input.bt.data();
    } else if (input.bt.empty() && input.bt_resident_stamp != 0) {
#if defined(NEURO_BTVIEW41)
        if (sparse) {
            // Only the synchronous pack borrows the cache. H2D reads its own output.
            const auto view = pearl::snapshot_cached_noisy_bt(input.bt_resident_stamp, bt_count);
            pack_compact_bt(uploads, view->data(), input.shape.cols);
            return uploads.bt_fallback.data();
        }
#endif
        pearl::copy_cached_noisy_bt(input.bt_resident_stamp, uploads.bt_fallback);
        if (uploads.bt_fallback.size() != bt_count)
            throw std::invalid_argument("cached noisy Bt does not match the bounded shape");
        src = uploads.bt_fallback.data();
    }
    if (!src)
        throw std::invalid_argument("CUDA backend input lengths do not match the bounded shape");
    if (!sparse) return src;
    pack_compact_bt(uploads, src, input.shape.cols);
    return uploads.bt_fallback.data();
}

void enqueue_panel(Resident& resident, const fullk::Input& input, Uploads& uploads,
                   std::int8_t* staging = nullptr, const JackpotScan* previous = nullptr,
                   SampleEvents* events = nullptr) {
    auto& signal_fallback = uploads.signal_fallback;
    const auto a_count = static_cast<std::size_t>(input.shape.rows) * fullk::inner;
    const auto bt_count = static_cast<std::size_t>(input.shape.cols) * fullk::inner;
    const auto row_bytes = static_cast<std::size_t>(fullk::inner);
    const auto stage = [&](const std::int8_t* row) -> const std::int8_t* {
        if (!staging) return row;
        std::memcpy(staging, row, row_bytes);
        return staging;
    };
    if (input.device_fuse_a) {
        CompactRows map{};
        if (resident.sparse != !input.signal_rows.empty())
            throw std::invalid_argument("inconsistent batch signal layout");
        // Map lives in kernel parameters. Old GPU slots are unreachable
        // after a seed reset or when a later mutation overwrites a row.
        for (std::size_t slot = 0; slot < input.signal_rows.size(); ++slot)
            map.slot[input.signal_rows[slot]] = static_cast<std::uint8_t>(slot + 1);
        const bool have_signal = resident.signal_stamp != 0 &&
                                 resident.signal_stamp == input.signal_stamp && resident.signal;
        bool signal_ready = false;
        if (have_signal && resident.signal_attempt == input.signal_attempt) {
            signal_ready = true;
        } else if (input.signal_attempt == 0 && input.signal_a.size() == row_bytes &&
                   input.changed_row >= 0 && input.changed_row < input.shape.rows) {
            // Zero-B attempt zero mutates exactly one row. Never retain rows
            // from a previous seed, including after a cancelled preparation.
            const auto offset = resident.sparse ? 0 : static_cast<std::size_t>(input.changed_row) * row_bytes;
            if (!resident.sparse)
                check(cudaMemsetAsync(resident.signal, 0, a_count, resident.stream),
                      "clear initial signal");
            check(cudaMemcpyAsync(resident.signal + offset, stage(input.signal_a.data()), row_bytes,
                                  cudaMemcpyHostToDevice, resident.stream),
                  "upload initial signal row");
            resident.signal_stamp = input.signal_stamp;
            resident.signal_attempt = 0;
            signal_ready = true;
        } else if (have_signal && input.signal_attempt == resident.signal_attempt + 1 &&
                   input.changed_row >= 0 && input.changed_row < input.shape.rows) {
            const auto offset = static_cast<std::size_t>(input.changed_row) * row_bytes;
            const std::int8_t* row = nullptr;
            if (input.signal_a.size() == row_bytes) row = input.signal_a.data();
            else if (input.signal_a.size() == a_count) row = input.signal_a.data() + offset;
            if (row) {
                const auto dest = resident.sparse ? input.signal_attempt * row_bytes : offset;
                check(cudaMemcpyAsync(resident.signal + dest, stage(row), row_bytes,
                                      cudaMemcpyHostToDevice, resident.stream),
                      "upload changed signal row");
                resident.signal_attempt = input.signal_attempt;
                signal_ready = true;
            }
        }
        if (!signal_ready) {
            const std::int8_t* signal_bytes = nullptr;
            if (input.signal_a.size() == a_count) {
                signal_bytes = input.signal_a.data();
            } else if (input.signal_stamp != 0) {
                pearl::copy_cached_signal(input.signal_stamp, input.signal_attempt, signal_fallback);
                if (signal_fallback.size() != a_count)
                    throw std::invalid_argument("cached signal A does not match the bounded shape");
                signal_bytes = signal_fallback.data();
            }
            if (!signal_bytes)
                throw std::invalid_argument("CUDA backend input lengths do not match the bounded shape");
            std::size_t bytes = a_count;
            if (resident.sparse) {
                // A rewind or a restored prefix can begin at any index.
                // Gather the final rows in slot order from this exact stamp.
                // Duplicate slots are harmless since the map picks the last.
                bytes = input.signal_rows.size() * row_bytes;
                uploads.packed_fallback.resize(bytes);
                for (std::size_t slot = 0; slot < input.signal_rows.size(); ++slot)
                    std::memcpy(uploads.packed_fallback.data() + slot * row_bytes,
                                signal_bytes + input.signal_rows[slot] * row_bytes, row_bytes);
                signal_bytes = uploads.packed_fallback.data();
            }
            check(cudaMemcpyAsync(resident.signal, signal_bytes, bytes, cudaMemcpyHostToDevice,
                                  resident.stream),
                  "upload signal A");
            resident.signal_stamp = input.signal_stamp;
            resident.signal_attempt = input.signal_attempt;
        }
        check(launch_fuse_noisy_a(resident.signal, input.a_noise_seed.data(), input.a_noise_label.data(),
                                  input.shape.rows, fullk::inner, fullk::rank, resident.pairs,
                                  resident.uniform, resident.a, resident.stream, resident.sparse ? &map : nullptr,
                                  resident.sparse, previous),
              "fuse noisy A");
    } else {
        check(cudaMemcpyAsync(resident.a, input.a.data(), a_count, cudaMemcpyHostToDevice, resident.stream),
              "upload noisy A");
    }
    // Stamp 0 always uploads. A matching stamp means this buffer still holds
    // those Bt bytes. Suspend and reallocation clear the stamp with the pointer.
    // An empty host Bt with that stamp is not a second copy: the bytes stay in
    // the process cache until the device actually needs them.
    const bool keep_bt = input.bt_resident_stamp != 0 &&
                         resident.bt_stamp == input.bt_resident_stamp &&
                         resident.bt != nullptr;
    if (!keep_bt) {
        const auto* bt_bytes = prepare_bt_upload(uploads, input, resident.sparse, bt_count);
        check(cudaMemcpyAsync(resident.bt, bt_bytes, bt_count, cudaMemcpyHostToDevice, resident.stream),
              "upload noisy Bt");
        resident.bt_stamp = input.bt_resident_stamp;
    }
    const auto launch = resident.sparse ? fullk::launch_packed_fullk : fullk::launch_fullk;
    if (events) events->record(1);
    check(launch(resident.a, resident.bt, resident.transcript, nullptr, input.shape, resident.stream),
          "launch full-K kernel");
    if (events) events->record(2);
}

} // namespace

std::vector<int> scan_cuda_batch(std::uint32_t count, const NextPanel& next, int device,
                                 const std::function<void()>& pending) {
    if (!count || count > batch_limit || !next || device < 0)
        throw std::invalid_argument("invalid CUDA batch");
    ComputeLease lease;
    std::lock_guard<std::mutex> lock(cache().mutex);
    select_device(device);
    const auto* first = next();
    if (!first) return {};
    const auto shape = first->shape;
    if (!fullk::batch_panel(shape) || count > batch_capacity(shape))
        throw std::invalid_argument("unsupported CUDA batch dimensions");
    const int tiles = static_cast<int>(fullk::tile_count(shape));
    Resident& resident = cache().resident;
    ensure_resident(resident, device, shape, shape.rows * fullk::inner, shape.cols * fullk::inner,
                    fullk::transcript_words(shape), 0, !first->signal_rows.empty());
    if (!resident.staging) {
        // Keep the result transfer asynchronous too. Pageable destinations
        // can block here for the entire scan before the host can do any work.
        check(cudaMallocHost(reinterpret_cast<void**>(&resident.staging),
                             batch_capacity(shape) * (fullk::inner + sizeof(unsigned))),
              "allocate pinned batch staging");
    }
    // Never queue a second device matrix. Stream ordering protects the
    // resident matrices and transcript. Only winner indices and row uploads
    // need separate slots until the group completes.
    Uploads uploads[batch_limit];
    auto* const indices = resident.staging + batch_capacity(shape) * fullk::inner;
    std::uint32_t used = 0;
    try {
        check(cudaMemsetAsync(resident.jackpot, 0xff, count * sizeof(unsigned), resident.stream),
              "clear batch indices");
        JackpotScan prior{};
        for (; used < count; ++used) {
            const auto* panel = used == 0 ? first : next();
            if (!panel) break;
            if (panel->shape.rows != shape.rows || panel->shape.cols != shape.cols ||
                !panel->device_fuse_a || !panel->device_jackpot)
                throw std::invalid_argument("unsupported CUDA batch panel");
            validate_panel(*panel, device);
            enqueue_panel(resident, *panel, uploads[used], resident.staging + used * fullk::inner,
                          prior.winner ? &prior : nullptr);
            if (resident.sparse) {
                // Capture before the next producer call, which may reuse *panel.
                prior.transcript = resident.transcript;
                prior.winner = resident.jackpot + used;
                prior.tiles = tiles;
                std::memcpy(prior.seed, panel->a_noise_seed.data(), sizeof prior.seed);
                std::memcpy(prior.bound, panel->jackpot_bound.data(), sizeof prior.bound);
            } else {
                check(launch_jackpot_scan(resident.transcript, tiles, panel->a_noise_seed.data(),
                                          panel->jackpot_bound.data(), resident.jackpot + used, resident.stream),
                      "launch batch jackpot scan");
            }
        }
        // A short producer and a one-panel group both leave one scan pending.
        if (prior.winner)
            check(launch_jackpot_scan(prior.transcript, prior.tiles, prior.seed, prior.bound, prior.winner,
                                      resident.stream), "launch final compact scan");
        if (used)
            check(cudaMemcpyAsync(indices, resident.jackpot, used * sizeof(unsigned),
                                  cudaMemcpyDeviceToHost, resident.stream), "read batch indices");
        if (pending && used == count) {
            // Let the driver submit buffered work before the host starts I/O.
            const auto state = cudaStreamQuery(resident.stream);
            if (state != cudaErrorNotReady) check(state, "query batch");
            pending();
        }
        check(cudaStreamSynchronize(resident.stream), "complete batch");
    } catch (...) {
        // A producer exception can occur after earlier uploads and scans.
        // Drain before releasing any host storage, and fail this worker.
        cudaStreamSynchronize(resident.stream);
        throw;
    }
    std::vector<int> results(used, -1);
    for (std::uint32_t i = 0; i < used; ++i) {
        unsigned winner;
        std::memcpy(&winner, indices + i * sizeof(winner), sizeof(winner));
        if (winner == 0xffffffffu) continue;
        if (winner >= static_cast<unsigned>(tiles))
            throw std::runtime_error("device jackpot index is outside the tile grid");
        results[i] = static_cast<int>(winner);
    }
    return results;
}

static fullk::Result compute_one(const fullk::Input& input, int device, TranscriptDownload download,
                                 CudaSample* sample, HostSubmission* issue, bool pin_index) {
    if ((sample || issue) && download != TranscriptDownload::winner)
        throw std::invalid_argument("CUDA attempt timing requires winning transcript mode");
    if (download != TranscriptDownload::full &&
        (download != TranscriptDownload::winner || !input.device_jackpot))
        throw std::invalid_argument("invalid CUDA transcript download mode");
    validate_panel(input, device);
    ComputeLease lease;
    std::lock_guard<std::mutex> lock(cache().mutex);
    select_device(device);
    const auto a_count = static_cast<std::size_t>(input.shape.rows) * fullk::inner;
    const auto bt_count = static_cast<std::size_t>(input.shape.cols) * fullk::inner;
    fullk::Result output;
    const auto transcript_count = fullk::transcript_words(input.shape);
    // Jackpot selection and the selected-tile check read the transcript only.
    // The kernel skips the final matrix store when this pointer is null.
    // A device jackpot miss does not value-initialize or download the host copy.
    ensure_resident(cache().resident, device, input.shape, a_count, bt_count, transcript_count, 0,
                    !input.signal_rows.empty());
    Resident& resident = cache().resident;
#if defined(NEURO_ROWUPLOAD37)
    // Only the ordinary compact worker. Do not mix the 6016 experiment
    // into the comparison. A later batch may reuse this entire allocation.
    const bool pinned_row = input.device_fuse_a && input.shape.rows == 1536 &&
                            input.shape.cols == 5120 && input.signal_a.size() == fullk::inner;
    if (pinned_row && !resident.staging) {
        check(cudaMallocHost(reinterpret_cast<void**>(&resident.staging),
                             batch_capacity(input.shape) * (fullk::inner + sizeof(unsigned))),
              "allocate pinned compact row staging");
    }
#endif
    void* index_staging = nullptr;
    if (pin_index && download == TranscriptDownload::winner && resident.sparse &&
        input.shape.rows == 1536 && input.shape.cols == 5120) {
        // Use the first index slot following all row slots in the batch layout.
        const auto capacity = batch_capacity(input.shape);
        if (!resident.staging) {
            void* allocation = nullptr;
            check(cudaMallocHost(&allocation, capacity * (fullk::inner + sizeof(unsigned))),
                  "allocate pinned index staging");
            resident.staging = static_cast<std::int8_t*>(allocation);
        }
        index_staging = resident.staging + capacity * fullk::inner;
    }
    Uploads uploads;
    std::optional<SampleEvents> timing;
    auto* events = sample ? &timing.emplace(resident.stream) : nullptr;
    DrainOnError drain{resident.stream};
    if (events) events->start();
    if (issue) issue->mark(HostSubmission::panel);
#if defined(NEURO_ROWUPLOAD37)
    enqueue_panel(resident, input, uploads, pinned_row ? resident.staging : nullptr,
                  nullptr, events);
#else
    enqueue_panel(resident, input, uploads, nullptr, nullptr, events);
#endif
    if (input.device_jackpot) {
        const int tiles = static_cast<int>(transcript_count / fullk::milestones);
        const int index = read_jackpot_index(resident, tiles, input.a_noise_seed.data(),
                                             input.jackpot_bound.data(), events, issue, index_staging);
        output.jackpot_evaluated = true;
        if (index < 0) {
            output.jackpot_hit = false;
            if (events) events->finish(*sample, false);
            return output;
        }
        const int tile_cols = input.shape.cols / fullk::hash_cols;
        output.jackpot_hit = true;
        output.jackpot_row = (index / tile_cols) * fullk::hash_rows;
        output.jackpot_col = (index % tile_cols) * fullk::hash_cols;
        if (download == TranscriptDownload::winner) {
            // read_jackpot_index checked index < tiles and completed the scan.
            // Fetch one word from each milestone plane. The result outlives
            // the stream drain on exceptions and is returned only after sync.
            output.winner.emplace(fullk::WinnerTranscript{input.shape, output.jackpot_row,
                                                          output.jackpot_col, {}});
            auto& words = output.winner->words;
            constexpr auto word = sizeof(std::uint32_t);
            check(cudaMemcpy2DAsync(words.data(), word, resident.transcript + index,
                                    word * tiles, word, words.size(), cudaMemcpyDeviceToHost,
                                    resident.stream), "download winning milestones");
            if (events) events->record(5);
            check(cudaStreamSynchronize(resident.stream), "complete winning milestone download");
            if (events) events->finish(*sample, true);
            return output;
        }
        output.transcript.resize(transcript_count);
        check(cudaMemcpyAsync(output.transcript.data(), resident.transcript,
                              transcript_count * sizeof(std::uint32_t), cudaMemcpyDeviceToHost,
                              resident.stream),
              "download transcript");
        check(cudaStreamSynchronize(resident.stream), "complete CUDA compute callback");
        return output;
    }
    output.transcript.resize(transcript_count);
    check(cudaMemcpyAsync(output.transcript.data(), resident.transcript,
                          transcript_count * sizeof(std::uint32_t), cudaMemcpyDeviceToHost,
                          resident.stream),
          "download transcript");
    check(cudaStreamSynchronize(resident.stream), "complete CUDA compute callback");
    // An invalidated ticket still owns this result until the synchronization
    // above. The Coordinator discards it before proof or submission.
    return output;
}

fullk::Result compute_cuda(const fullk::Input& input, int device, TranscriptDownload download,
                           CudaSample* sample, HostSubmission* issue) {
    return compute_one(input, device, download, sample, issue, false);
}

#if defined(NEURO_PININDEX44)
fullk::Result detail::compute_pinned_winner(const fullk::Input& input, int device,
                                             CudaSample* sample, HostSubmission* issue) {
    return compute_one(input, device, TranscriptDownload::winner, sample, issue, true);
}
#endif

int scan_resident_jackpot(const std::uint8_t seed[32], const std::uint8_t bound[32], fullk::Shape shape,
                          int device) {
    if (!seed || !bound) throw std::invalid_argument("jackpot scan requires a seed and a bound");
    fullk::validate_shape(shape);
    if (device < 0) throw std::invalid_argument("CUDA device index must be non-negative");
    ComputeLease lease;
    std::lock_guard<std::mutex> lock(cache().mutex);
    check(cudaSetDevice(device), "cudaSetDevice");
    Resident& resident = cache().resident;
    if (resident.device != device || resident.rows != shape.rows || resident.cols != shape.cols ||
        !resident.transcript || !resident.jackpot || !resident.stream)
        throw std::runtime_error("resident transcript does not match the jackpot scan");
    const int tiles = static_cast<int>(fullk::tile_count(shape));
    return read_jackpot_index(resident, tiles, seed, bound);
}

void reclaim_idle_cuda_context() {
    // All work in this standalone worker has already synchronized. Clear
    // every cached pointer, stream and stamp before dropping its context.
    std::lock_guard<std::mutex> lock(cache().mutex);
    auto& resident = cache().resident;
    if (resident.device < 0) return;
    check(cudaSetDevice(resident.device), "select idle worker");
    const auto freed = release(resident);
    cache().checked_device = -1;
    check(cudaDeviceReset(), "release idle worker context");
    check(freed, "release idle CUDA buffers");
}

int cuda_device_count() {
    int count = 0;
    check(cudaGetDeviceCount(&count), "cudaGetDeviceCount");
    return count;
}

std::string cuda_pci_bus(int device) {
    char bus[32]{};
    return cudaDeviceGetPCIBusId(bus, sizeof bus, device) == cudaSuccess ? bus : "";
}

std::string cuda_device_name(int device) {
    if (device < 0) throw std::invalid_argument("CUDA device index must be non-negative");
    cudaDeviceProp prop{};
    check(cudaGetDeviceProperties(&prop, device), "cudaGetDeviceProperties");
    return prop.name;
}

} // namespace neuro::host
