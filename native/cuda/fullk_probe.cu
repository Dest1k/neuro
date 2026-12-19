// Full-K arithmetic verification against independently generated fixed vectors.
// This program does not generate Pearl noise/proofs, connect to a pool, or mine.
#include "neuro/fullk_cuda.cuh"
#include "fixtures/fullk_golden.hpp"
#include "compact_layout.cuh"

#include <cuda_runtime.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace fullk = neuro::fullk;

namespace {

std::string quote(const std::string& text) {
    std::ostringstream out;
    out << '"';
    constexpr char hex[] = "0123456789abcdef";
    for (unsigned char ch : text) {
        if (ch == '"' || ch == '\\') out << '\\' << char(ch);
        else if (ch < 32) out << "\\u00" << hex[ch >> 4] << hex[ch & 15];
        else out << char(ch);
    }
    out << '"';
    return out.str();
}

void check(cudaError_t error, const char* operation) {
    if (error != cudaSuccess)
        throw std::runtime_error(std::string(operation) + ": " + cudaGetErrorString(error));
}

template<class T> class DeviceBuffer {
public:
    explicit DeviceBuffer(std::size_t count) : count_(count) {
        check(cudaMalloc(reinterpret_cast<void**>(&pointer_), count_ * sizeof(T)), "cudaMalloc");
    }
    ~DeviceBuffer() { if (pointer_) (void)cudaFree(pointer_); }
    DeviceBuffer(const DeviceBuffer&) = delete;
    DeviceBuffer& operator=(const DeviceBuffer&) = delete;
    T* data() const { return pointer_; }
    std::size_t bytes() const { return count_ * sizeof(T); }
    void release() {
        T* pointer = pointer_;
        pointer_ = nullptr;
        check(cudaFree(pointer), "cudaFree");
    }
private:
    T* pointer_ = nullptr;
    std::size_t count_;
};

template<class T>
void compare(const std::vector<T>& actual, const T* expected, std::size_t count,
             const char* name, const char* field) {
    if (actual.size() != count)
        throw std::runtime_error(std::string(name) + ": wrong output size");
    for (std::size_t index = 0; index < count; ++index) {
        if (actual[index] != expected[index]) {
            std::ostringstream error;
            error << name << ' ' << field << '[' << index << "]: got "
                  << actual[index] << ", expected " << expected[index];
            throw std::runtime_error(error.str());
        }
    }
}

constexpr const char* kTimingInterval =
    "cuda_events_around_queued_launches_excluding_transfers";
constexpr const char* kPanelCase = "reference_coordinate_mix";
constexpr std::uint32_t kPanelSeed = 0x12345678u;

void require_panel_shape(int rows, int cols) {
    // Pearl-shaped panels only. The 16-multiple kernel bound is wider; this
    // measurement stays inside the proof/input contract of multiples of 128.
    if (!fullk::valid_panel({rows, cols})) {
        throw std::invalid_argument(
            "panel rows and cols must be multiples of 128 in [128, 1024] or "
#ifdef NEURO_GB202GEO1
            "1024 rows with 2048, 4096, 8192 or 16384 columns, 1536 rows with 5120 or 6016 columns, "
#else
            "1024 rows with 2048, 4096, 8192 or 16384 columns, 1536 rows with 5120 columns, "
#endif
            "or 2048, 4096 or 8192 rows with 8192 columns");
    }
}

#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
void report_packed_resources(int device, const cudaDeviceProp& properties, fullk::Shape shape) {
    if (properties.major != 12 || properties.minor != 0 || properties.multiProcessorCount < 1)
        throw std::runtime_error("Packed resource query requires SM120");
    fullk::PackedKernelResources resources;
    check(fullk::packed_kernel_resources(resources), "query production packed kernel resources");
    const auto& f = resources.attributes;
    if (f.binaryVersion != 120 || resources.max_cta_per_sm < 1)
        throw std::runtime_error("Missing resident SM120 packed kernel");
    const int capacity = resources.max_cta_per_sm * properties.multiProcessorCount;
    std::cout << R"({"schema":"neuro.fullk_packed_resources.v1","status":"PASS","type":"kernel")"
              << R"(,"launch":"neuro::fullk::launch_packed_fullk")"
#ifdef NEURO_STOREC42
              << R"(,"variant":"transcript_no_c")"
#else
              << R"(,"variant":"transcript")"
#endif
              << R"(,"specialization":)" << quote(resources.specialization)
              << R"(,"ordinal":)" << device << R"(,"device":)" << quote(properties.name)
              << R"(,"sm_count":)" << properties.multiProcessorCount
              << R"(,"rows":)" << shape.rows << R"(,"cols":)" << shape.cols
              << R"(,"ctas":)" << (shape.rows / 128) * (shape.cols / 128)
              << R"(,"threads_per_cta":)" << resources.threads_per_cta
              << R"(,"dynamic_shared_bytes":)" << resources.dynamic_shared_bytes
              << R"(,"num_regs":)" << f.numRegs << R"(,"shared_bytes":)" << f.sharedSizeBytes
              << R"(,"local_bytes":)" << f.localSizeBytes << R"(,"binary_version":)" << f.binaryVersion
              << R"(,"ptx_version":)" << f.ptxVersion << R"(,"max_cta_per_sm":)" << resources.max_cta_per_sm
              << R"(,"capacity_ctas":)" << capacity
              << R"(,"launches":0,"gpu_execution_observed":false,"mining_evidence":false})" << std::endl;
    if (!std::cout.good()) throw std::runtime_error("Cannot write packed resource report");
}
#endif

// One sample: verify the named gold fixture, then time a fixed batch of queued
// launches. Transfers, poison memsets, and the host compare stay outside the
// CUDA-event interval. This is not a hashrate or a pool measurement.
void record_launch_interval(const cudaDeviceProp& properties, const std::string& selected_case,
                            int repeats, bool& gpu_observed) {
    const neuro::golden::Fixture* fixture = nullptr;
    for (const auto& item : neuro::golden::fixtures) {
        if (selected_case == item.name) fixture = &item;
    }
    if (fixture == nullptr) throw std::invalid_argument("Unknown fixture name");
    const auto input = fullk::make_input(fixture->shape, fixture->pattern, fixture->seed);
    DeviceBuffer<std::int8_t> a(input.a.size()), bt(input.bt.size());
    DeviceBuffer<std::uint32_t> transcript(fixture->transcript_count);
    DeviceBuffer<std::int32_t> final_c(fixture->final_count);
    check(cudaMemcpy(a.data(), input.a.data(), a.bytes(), cudaMemcpyHostToDevice), "copy A");
    check(cudaMemcpy(bt.data(), input.bt.data(), bt.bytes(), cudaMemcpyHostToDevice), "copy Bt");

    auto read_and_compare = [&]() {
        std::vector<std::uint32_t> words(fixture->transcript_count);
        check(cudaMemcpy(words.data(), transcript.data(), transcript.bytes(), cudaMemcpyDeviceToHost),
              "read transcript");
        compare(words, fixture->transcript, fixture->transcript_count, fixture->name, "transcript");
        std::vector<std::int32_t> values(fixture->final_count);
        check(cudaMemcpy(values.data(), final_c.data(), final_c.bytes(), cudaMemcpyDeviceToHost),
              "read final C");
        compare(values, fixture->final_c, fixture->final_count, fixture->name, "final C");
    };
    check(cudaMemset(transcript.data(), 0xa5, transcript.bytes()), "poison transcript");
    check(cudaMemset(final_c.data(), 0x5a, final_c.bytes()), "poison final C");
    check(fullk::launch_fullk(a.data(), bt.data(), transcript.data(), final_c.data(), fixture->shape),
          "launch full-K kernel");
    check(cudaDeviceSynchronize(), "synchronize full-K kernel");
    gpu_observed = true;
    read_and_compare();

    check(cudaMemset(transcript.data(), 0xa5, transcript.bytes()), "poison transcript before timing");
    check(cudaMemset(final_c.data(), 0x5a, final_c.bytes()), "poison final C before timing");
    check(cudaDeviceSynchronize(), "drain poison before timing");
    cudaEvent_t start = nullptr, stop = nullptr;
    try {
        check(cudaEventCreate(&start), "cudaEventCreate");
        check(cudaEventCreate(&stop), "cudaEventCreate");
        check(cudaEventRecord(start), "record start");
        for (int index = 0; index < repeats; ++index) {
            check(fullk::launch_fullk(a.data(), bt.data(), transcript.data(), final_c.data(), fixture->shape),
                  "timed launch");
        }
        check(cudaEventRecord(stop), "record stop");
        check(cudaEventSynchronize(stop), "synchronize timing");
        float milliseconds = 0.f;
        check(cudaEventElapsedTime(&milliseconds, start, stop), "elapsed");
        if (!std::isfinite(milliseconds) || milliseconds <= 0.f)
            throw std::runtime_error("kernel interval was not a positive finite time");
        read_and_compare();
        char elapsed[64];
        if (std::snprintf(elapsed, sizeof elapsed, "%.9f", static_cast<double>(milliseconds) / 1000.0) < 0)
            throw std::runtime_error("elapsed formatting failed");
        std::cout << "{\"schema\":\"neuro.fullk_kernel_time.v1\",\"status\":\"PASS\","
                  << "\"exact\":true,\"gpu_execution_observed\":true,\"device\":" << quote(properties.name)
                  << ",\"compute_capability\":" << quote(std::to_string(properties.major) + "." + std::to_string(properties.minor))
                  << ",\"case\":" << quote(fixture->name)
                  << ",\"rows\":" << fixture->shape.rows << ",\"cols\":" << fixture->shape.cols
                  << ",\"k\":4096,\"launches\":" << repeats
                  << ",\"interval\":" << quote(kTimingInterval)
                  << ",\"elapsed_s\":" << elapsed
                  << ",\"mining_evidence\":false,\"hashrate\":null}\n";
    } catch (...) {
        if (stop) cudaEventDestroy(stop);
        if (start) cudaEventDestroy(start);
        throw;
    }
    cudaEventDestroy(stop);
    cudaEventDestroy(start);
}

void upload_packed(DeviceBuffer<std::int8_t>& dest, const std::vector<std::int8_t>& dense,
                   int rows, bool is_a) {
    std::vector<std::int8_t> packed(dense.size());
    for (int p = 0; p < rows; ++p) {
        // Walk physical slots. Only A's permutation is its own inverse.
        const int row = is_a ? neuro::compact::a_row(p) : neuro::compact::bt_row(p);
        if (row < 0 || row >= rows) throw std::runtime_error("Invalid compact row");
        for (int k = 0; k < fullk::inner; k += 16) {
            const int offset = neuro::compact::offset(p, k);
            if (offset < 0 || offset > rows * fullk::inner - 16 || offset % 16)
                throw std::runtime_error("Invalid compact vector offset");
            std::copy_n(dense.data() + row * fullk::inner + k, 16, packed.data() + offset);
        }
    }
    check(cudaMemcpy(dest.data(), packed.data(), dest.bytes(), cudaMemcpyHostToDevice),
          is_a ? "copy packed A" : "copy packed Bt");
}

// One Pearl-shaped panel checked against the scalar reference, then optionally
// timed. The reference run is outside the CUDA-event interval. Not a hashrate.
void record_reference_panel(const cudaDeviceProp& properties, int rows, int cols,
                            int repeats, bool& gpu_observed) {
    require_panel_shape(rows, cols);
    const fullk::Shape shape{rows, cols};
    const auto input = fullk::make_input(shape, fullk::Pattern::coordinate_mix, kPanelSeed);
    const auto expected = fullk::reference(input);
    DeviceBuffer<std::int8_t> a(input.a.size()), bt(input.bt.size());
    DeviceBuffer<std::uint32_t> transcript(expected.transcript.size());
    DeviceBuffer<std::int32_t> final_c(expected.final_c.size());
    check(cudaMemcpy(a.data(), input.a.data(), a.bytes(), cudaMemcpyHostToDevice), "copy A");
    check(cudaMemcpy(bt.data(), input.bt.data(), bt.bytes(), cudaMemcpyHostToDevice), "copy Bt");
    auto compare_outputs = [&](bool keep_c) {
        std::vector<std::uint32_t> words(expected.transcript.size());
        check(cudaMemcpy(words.data(), transcript.data(), transcript.bytes(), cudaMemcpyDeviceToHost),
              "read transcript");
        compare(words, expected.transcript.data(), expected.transcript.size(), kPanelCase, "transcript");
        if (!keep_c) return;
        std::vector<std::int32_t> values(expected.final_c.size());
        check(cudaMemcpy(values.data(), final_c.data(), final_c.bytes(), cudaMemcpyDeviceToHost),
              "read final C");
        compare(values, expected.final_c.data(), expected.final_c.size(), kPanelCase, "final C");
    };
    int launches = 0;
    auto launch_once = [&](bool keep_c, bool packed = false) {
        check(cudaMemset(transcript.data(), 0xa5, transcript.bytes()), "poison transcript");
        if (keep_c) check(cudaMemset(final_c.data(), 0x5a, final_c.bytes()), "poison final C");
        const auto launch = packed ? fullk::launch_packed_fullk : fullk::launch_fullk;
        check(launch(a.data(), bt.data(), transcript.data(), keep_c ? final_c.data() : nullptr, shape, nullptr),
              packed ? "launch packed full-K kernel" : "launch full-K kernel");
        check(cudaDeviceSynchronize(), "synchronize full-K kernel");
        gpu_observed = true;
        ++launches;
        compare_outputs(keep_c);
    };
    launch_once(true);
    if (repeats == 0) {
        launch_once(false);
        if (fullk::compact_panel(shape)) {
            upload_packed(a, input.a, rows, true);
            upload_packed(bt, input.bt, cols, false);
            launch_once(true, true);
            launch_once(false, true);
        }
        std::cout << "{\"schema\":\"neuro.fullk_probe.v1\",\"status\":\"PASS\","
                  << "\"exact\":true,\"gpu_execution_observed\":true,\"device\":" << quote(properties.name)
                  << ",\"compute_capability\":" << quote(std::to_string(properties.major) + "." + std::to_string(properties.minor))
                  << ",\"case\":" << quote(kPanelCase)
                  << ",\"rows\":" << rows << ",\"cols\":" << cols
                  << ",\"seed\":" << kPanelSeed
                  << ",\"cases\":1,\"launches\":" << launches
                  << ",\"k\":4096,\"mining_evidence\":false,\"hashrate\":null}\n";
        return;
    }
    check(cudaMemset(transcript.data(), 0xa5, transcript.bytes()), "poison transcript before timing");
    check(cudaMemset(final_c.data(), 0x5a, final_c.bytes()), "poison final C before timing");
    check(cudaDeviceSynchronize(), "drain poison before timing");
    cudaEvent_t start = nullptr, stop = nullptr;
    try {
        check(cudaEventCreate(&start), "cudaEventCreate");
        check(cudaEventCreate(&stop), "cudaEventCreate");
        check(cudaEventRecord(start), "record start");
        for (int index = 0; index < repeats; ++index) {
            check(fullk::launch_fullk(a.data(), bt.data(), transcript.data(), final_c.data(), shape),
                  "timed launch");
        }
        check(cudaEventRecord(stop), "record stop");
        check(cudaEventSynchronize(stop), "synchronize timing");
        float milliseconds = 0.f;
        check(cudaEventElapsedTime(&milliseconds, start, stop), "elapsed");
        if (!std::isfinite(milliseconds) || milliseconds <= 0.f)
            throw std::runtime_error("kernel interval was not a positive finite time");
        compare_outputs(true);
        char elapsed[64];
        if (std::snprintf(elapsed, sizeof elapsed, "%.9f", static_cast<double>(milliseconds) / 1000.0) < 0)
            throw std::runtime_error("elapsed formatting failed");
        std::cout << "{\"schema\":\"neuro.fullk_kernel_time.v1\",\"status\":\"PASS\","
                  << "\"exact\":true,\"gpu_execution_observed\":true,\"device\":" << quote(properties.name)
                  << ",\"compute_capability\":" << quote(std::to_string(properties.major) + "." + std::to_string(properties.minor))
                  << ",\"case\":" << quote(kPanelCase)
                  << ",\"rows\":" << rows << ",\"cols\":" << cols
                  << ",\"seed\":" << kPanelSeed
                  << ",\"k\":4096,\"launches\":" << repeats
                  << ",\"interval\":" << quote(kTimingInterval)
                  << ",\"elapsed_s\":" << elapsed
                  << ",\"mining_evidence\":false,\"hashrate\":null}\n";
    } catch (...) {
        if (stop) cudaEventDestroy(stop);
        if (start) cudaEventDestroy(start);
        throw;
    }
    cudaEventDestroy(stop);
    cudaEventDestroy(start);
}

int host_validation() {
    // Every call must be rejected before any CUDA runtime operation. Non-null
    // pointers below are host placeholders. No call may dereference them.
    alignas(16) std::int8_t a[16]{}, bt[16]{};
    std::uint32_t transcript = 0;
    std::int32_t final_c = 0;
    std::size_t checks = 0;
    for (auto shape : {fullk::Shape{0,16}, {16,0}, {-16,16}, {16,-16},
                       {15,16}, {16,17}, {1040,16}, {16,1040},
                       {std::numeric_limits<int>::max(),16}}) {
        if (fullk::launch_fullk(a, bt, &transcript, &final_c, shape) != cudaErrorInvalidValue)
            throw std::runtime_error("Invalid shape was not rejected at the host boundary");
        ++checks;
    }
    for (int missing = 0; missing < 3; ++missing) {
        auto result = fullk::launch_fullk(missing == 0 ? nullptr : a,
                                         missing == 1 ? nullptr : bt,
                                         missing == 2 ? nullptr : &transcript,
                                         nullptr, {16,16});
        if (result != cudaErrorInvalidValue)
            throw std::runtime_error("Null required buffer was not rejected at the host boundary");
        ++checks;
    }
    constexpr fullk::Shape compact{1536, 5120};
    auto reject_packed = [&](const std::int8_t* lhs, const std::int8_t* rhs, std::uint32_t* words,
                             std::int32_t* values, fullk::Shape shape, const char* reason) {
        if (fullk::launch_packed_fullk(lhs, rhs, words, values, shape) != cudaErrorInvalidValue)
            throw std::runtime_error(std::string("Expected cudaErrorInvalidValue for packed full-K ") + reason);
        ++checks;
    };
    for (auto shape : {fullk::Shape{0, 5120}, {1536, 0}, {1024, 8192}})
        reject_packed(a, bt, &transcript, &final_c, shape, "non-compact shape");
    reject_packed(nullptr, bt, &transcript, &final_c, compact, "null A");
    reject_packed(a, nullptr, &transcript, &final_c, compact, "null Bt");
    reject_packed(a, bt, nullptr, &final_c, compact, "null transcript");
    // Exercise half the required alignment to catch accidentally weaker checks.
    alignas(4) std::uint8_t scratch[8]{};
    reject_packed(a + 8, bt, &transcript, &final_c, compact, "misaligned A");
    reject_packed(a, bt + 8, &transcript, &final_c, compact, "misaligned Bt");
    reject_packed(a, bt, reinterpret_cast<std::uint32_t*>(scratch + 2), &final_c, compact, "misaligned transcript");
    reject_packed(a, bt, &transcript, reinterpret_cast<std::int32_t*>(scratch + 2), compact, "misaligned final C");
    std::cout << "{\"schema\":\"neuro.fullk_host_validation.v1\",\"status\":\"PASS\","
              << "\"checks\":" << checks << ",\"gpu_execution_observed\":false,"
              << "\"mining_evidence\":false}\n";
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    bool gpu_observed = false;
    std::size_t launches = 0, checked_transcript = 0, checked_final = 0, cases = 0;
    try {
        if (argc == 2 && std::string(argv[1]) == "--host-validation") return host_validation();
        int device = 0, time_launches = 0, panel_rows = 0, panel_cols = 0;
#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
        bool packed_resources = false;
        int device_options = 0;
#endif
        std::string selected_case;
        for (int index = 1; index < argc; ++index) {
            const std::string arg = argv[index];
            if (arg == "--help") {
                std::cout << "Usage: neuro_fullk_probe [--device N] [--case NAME]\n"
                             "       neuro_fullk_probe --device N --case NAME --time-launches N\n"
                             "       neuro_fullk_probe --device N --panel-rows R --panel-cols C [--time-launches N]\n"
#ifdef NEURO_STOREC42
                             "       neuro_fullk_probe --device N --packed-resources --panel-rows 1536 --panel-cols 5120\n"
#elif defined(NEURO_GB202GEO1)
                             "       neuro_fullk_probe --device N --packed-resources --panel-rows 1536 --panel-cols 5120|6016\n"
#endif
                             "       neuro_fullk_probe --host-validation\n"
#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
                             "Packed resources query uses the CUDA device without launching kernels.\n"
#endif
                             "Default: verify all fixed arithmetic fixtures on the GPU.\n"
                             "--time-launches (8..64) times that many queued launches with CUDA events.\n"
                             "Panel mode checks one coordinate_mix panel against the scalar reference.\n";
                return 0;
            }
            if (arg == "--device" && index + 1 < argc) {
#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
                ++device_options;
#endif
                const std::string value = argv[++index];
                std::size_t consumed = 0;
                device = std::stoi(value, &consumed);
                if (consumed != value.size() || device < 0)
                    throw std::invalid_argument("device must be a non-negative integer");
#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
            } else if (arg == "--packed-resources") {
                if (packed_resources) throw std::invalid_argument("--packed-resources was given twice");
                packed_resources = true;
#endif
            } else if (arg == "--case" && index + 1 < argc) {
                selected_case = argv[++index];
            } else if (arg == "--time-launches" && index + 1 < argc) {
                if (time_launches != 0)
                    throw std::invalid_argument("time-launches was given twice");
                const std::string value = argv[++index];
                std::size_t consumed = 0;
                time_launches = std::stoi(value, &consumed);
                if (consumed != value.size() || time_launches < 8 || time_launches > 64)
                    throw std::invalid_argument("time-launches must be an integer from 8 to 64");
            } else if ((arg == "--panel-rows" || arg == "--panel-cols") && index + 1 < argc) {
                int& slot = arg == "--panel-rows" ? panel_rows : panel_cols;
                if (slot != 0) throw std::invalid_argument("panel dimension was given twice");
                const std::string value = argv[++index];
                std::size_t consumed = 0;
                const int parsed = std::stoi(value, &consumed);
                if (consumed != value.size() || parsed <= 0)
                    throw std::invalid_argument("panel dimension must be a positive integer");
                slot = parsed;
            } else throw std::invalid_argument("Unknown or incomplete command line option: " + arg);
        }
        if ((panel_rows == 0) != (panel_cols == 0))
            throw std::invalid_argument("panel rows and cols are both required");
        if (panel_rows != 0 && !selected_case.empty())
            throw std::invalid_argument("panel mode does not take a gold fixture");
#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
        if (packed_resources && (device_options != 1 || time_launches != 0 ||
                                 !fullk::compact_panel({panel_rows, panel_cols})))
            throw std::invalid_argument("--packed-resources requires one --device and a compact panel without timing");
#endif
        if (panel_rows != 0) require_panel_shape(panel_rows, panel_cols);
        if (!selected_case.empty()) {
            bool exists = false;
            for (const auto& fixture : neuro::golden::fixtures)
                exists = exists || selected_case == fixture.name;
            if (!exists) throw std::invalid_argument("Unknown fixture name");
        }
        check(cudaSetDevice(device), "cudaSetDevice");
        cudaDeviceProp properties{};
        check(cudaGetDeviceProperties(&properties, device), "cudaGetDeviceProperties");
        if (properties.major < 8 || properties.warpSize != 32)
            throw std::runtime_error("Probe requires INT8 MMA support and 32-thread warps");
#if defined(NEURO_GB202GEO1) || defined(NEURO_STOREC42)
        if (packed_resources) {
            report_packed_resources(device, properties, {panel_rows, panel_cols});
            return 0;
        }
#endif
        if (panel_rows != 0) {
            record_reference_panel(properties, panel_rows, panel_cols, time_launches, gpu_observed);
            return 0;
        }
        if (time_launches != 0) {
            if (selected_case.empty())
                throw std::invalid_argument("--time-launches requires one --case");
            record_launch_interval(properties, selected_case, time_launches, gpu_observed);
            return 0;
        }

        for (const auto& fixture : neuro::golden::fixtures) {
            if (!selected_case.empty() && selected_case != fixture.name) continue;
            const auto input = fullk::make_input(fixture.shape, fixture.pattern, fixture.seed);
            DeviceBuffer<std::int8_t> a(input.a.size()), bt(input.bt.size());
            DeviceBuffer<std::uint32_t> transcript(fixture.transcript_count);
            DeviceBuffer<std::int32_t> final_c(fixture.final_count);
            check(cudaMemcpy(a.data(), input.a.data(), a.bytes(), cudaMemcpyHostToDevice), "copy A");
            check(cudaMemcpy(bt.data(), input.bt.data(), bt.bytes(), cudaMemcpyHostToDevice), "copy Bt");
            // Also exercise the production-facing path that omits the full C
            // matrix while retaining every milestone word.
            for (bool keep_c : {true, false}) {
                check(cudaMemset(transcript.data(), 0xa5, transcript.bytes()), "poison transcript");
                if (keep_c) check(cudaMemset(final_c.data(), 0x5a, final_c.bytes()), "poison final C");
                check(fullk::launch_fullk(a.data(), bt.data(), transcript.data(),
                                         keep_c ? final_c.data() : nullptr, fixture.shape), "launch full-K kernel");
                check(cudaDeviceSynchronize(), "synchronize full-K kernel");
                gpu_observed = true;
                ++launches;
                std::vector<std::uint32_t> words(fixture.transcript_count);
                check(cudaMemcpy(words.data(), transcript.data(), transcript.bytes(), cudaMemcpyDeviceToHost), "read transcript");
                compare(words, fixture.transcript, fixture.transcript_count, fixture.name, "transcript");
                checked_transcript += words.size();
                if (keep_c) {
                    std::vector<std::int32_t> values(fixture.final_count);
                    check(cudaMemcpy(values.data(), final_c.data(), final_c.bytes(), cudaMemcpyDeviceToHost), "read final C");
                    compare(values, fixture.final_c, fixture.final_count, fixture.name, "final C");
                    checked_final += values.size();
                }
            }
            a.release(); bt.release(); transcript.release(); final_c.release();
            ++cases;
        }
        std::cout << "{\"schema\":\"neuro.fullk_probe.v1\",\"status\":\"PASS\","
                  << "\"exact\":true,\"gpu_execution_observed\":true,\"device\":" << quote(properties.name)
                  << ",\"compute_capability\":" << quote(std::to_string(properties.major)+"."+std::to_string(properties.minor))
                  << ",\"cases\":" << cases << ",\"launches\":" << launches
                  << ",\"transcript_words_checked\":" << checked_transcript
                  << ",\"final_c_values_checked\":" << checked_final
                  << ",\"k\":4096,\"rank\":128,\"mining_evidence\":false,\"hashrate\":null}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cout << "{\"schema\":\"neuro.fullk_probe.v1\",\"status\":\"FAIL\",\"exact\":false,"
                  << "\"gpu_execution_observed\":" << (gpu_observed ? "true" : "false")
                  << ",\"completed_launches\":" << launches << ",\"error\":" << quote(error.what())
                  << ",\"mining_evidence\":false,\"hashrate\":null}\n";
        return 1;
    }
}
