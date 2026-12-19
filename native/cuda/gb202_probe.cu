// SPDX-License-Identifier: MIT
// Include the actual anonymous kernels without exporting a
// new launch API or adding experiments to the miner's shape whitelist.
#include "fullk_kernel.cu"
#include "compact_layout.cuh"

#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <csignal>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#ifdef __linux__
#include <time.h>
#endif

namespace neuro::fullk {
#ifdef NEURO_GB202_PTXAS_PAIR
const void* gb202_o1_kernel();
constexpr bool paired_ptxas = true;
#else
constexpr bool paired_ptxas = false;
#endif
#ifdef NEURO_GB202_STRIPE_PAIR
constexpr bool stripe_pair = true;
#else
constexpr bool stripe_pair = false;
#endif

namespace {

struct Case {
    Shape shape;
    int ctas;
    std::uint32_t expected;
};

// Fingerprints from independent Python scalar products with LCG skip-ahead.
// Order: all 32 milestone words at the first, central and last 8x16 tile.
constexpr Case cases[] = {
    {{1536, 5120},  480, 0x21c29048u},
    {{1536, 5888},  552, 0x87d9d309u},
    {{1536, 6016},  564, 0x244a3fb5u},
    {{1536, 6144},  576, 0x64705143u},
    {{3072, 6016}, 1128, 0xdb0a1a53u},
};
constexpr int min_m = 1536, max_m = 3072, max_total = 3072 + 6016;
constexpr int threads = 128;
constexpr int tiles(Shape s) { return s.rows / hash_rows * (s.cols / hash_cols); }
constexpr std::uint64_t macs(Shape s) { return std::uint64_t(s.rows) * s.cols * inner; }
static_assert(macs(cases[0].shape) == 32212254720ull);

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

volatile std::sig_atomic_t stopped = 0;
void stop(int) { stopped = 1; }
using Clock = std::chrono::steady_clock;
Clock::time_point deadline;

void checkpoint() {
    require(!stopped, "interrupted");
    require(Clock::now() < deadline, "time budget expired");
}

struct Options {
    bool host = false;
    int device = -1, pairs = 3, reps = 8, timeout_ms = 30000;
    std::string shape = "all";
};

int number(const std::string& value, int lo, int hi) {
    int v = 0;
    const auto end = value.data() + value.size();
    const auto res = std::from_chars(value.data(), end, v);
    require(res.ec == std::errc{} && res.ptr == end && v >= lo && v <= hi,
            "invalid numeric argument");
    return v;
}

Options options(int argc, char** argv) {
    Options o;
    std::vector<std::string> seen;
    for (int i = 1; i < argc; ++i) {
        const std::string key = argv[i];
        require(std::find(seen.begin(), seen.end(), key) == seen.end(), "duplicate argument");
        seen.push_back(key);
        if (key == "--host-only") { o.host = true; continue; }
        require(++i < argc, "missing argument value");
        const std::string arg = argv[i];
        if (key == "--device") o.device = number(arg, 0, 65535);
        else if (key == "--pairs") o.pairs = number(arg, 1, 128);
        else if (key == "--reps") o.reps = number(arg, 1, 32);
        else if (key == "--timeout-ms") o.timeout_ms = number(arg, 1, 90000);
        else if (key == "--shape") o.shape = arg;
        else throw std::runtime_error("unknown argument");
    }
    require(o.host != (o.device >= 0), "select exactly one of --device ORDINAL and --host-only");
    return o;
}

// Dense A followed by dense Bt is a prefix of one stream for every case.
// Permutations preserve each 128-row group, so packed Bt can start at any
// of the selected M offsets. All timed launches use resident operands.
using Bytes = std::vector<std::int8_t>;
Bytes dense_input() {
    Bytes dense(max_total * inner);
    std::uint32_t state = 131;
    auto next = [&]() { state = state * 1664525u + 1013904223u; return int(state >> 26); };
    for (int row = 0; row < max_total; ++row) {
        if (row % 128 == 0) checkpoint();
        for (int k = 0; k < inner; ++k) {
            const int a = next();
            dense[row * inner + k] = static_cast<std::int8_t>(a - next());
        }
    }
    return dense;
}

Bytes pack(const Bytes& dense, bool bt) {
    const int origin = bt ? min_m : 0;
    const int rows = bt ? max_total - min_m : max_m;
    Bytes packed(rows * inner);
    for (int physical = 0; physical < rows; ++physical) {
        if (physical % 128 == 0) checkpoint();
        const int logical = bt ? compact::bt_row(physical) : compact::a_row(physical);
        for (int k = 0; k < inner; ++k)
            packed[compact::offset(physical, k)] = dense[(origin + logical) * inner + k];
    }
    // Independent inverse mapping. Verify every signed byte even in --host-only.
    for (int r = 0; r < rows; ++r) {
        if (r % 128 == 0) checkpoint();
        const int physical = bt
            ? (r & ~63) | ((r >> 3) & 6) | ((r & 14) << 2) | (r & 1)
            : (r & ~63) | ((r & 7) << 3) | ((r >> 3) & 7);
        const int first = physical / 128 * inner * 128 + (physical % 128) * 64;
        for (int k = 0; k < inner; ++k) {
            const int pos = first + k / 64 * 8192 + ((k % 64) ^ ((physical / 2 % 4) * 16));
            require(dense[(origin + r) * inner + k] == packed[pos], "packed input mismatch");
        }
    }
    return packed;
}

struct Tile {
    int row, col;
    std::array<std::uint32_t, milestones> words{};
    std::array<std::int32_t, hash_rows * hash_cols> cells{};
};
using Samples = std::array<Tile, 3>;

Samples oracle(const Bytes& dense, Shape s) {
    Samples selected{{{0, 0}, {s.rows / 2, s.cols / 2}, {s.rows - hash_rows, s.cols - hash_cols}}};
    for (auto& tile : selected) {
        for (int i = 0; i < hash_rows; ++i) {
            for (int j = 0; j < hash_cols; ++j) {
                const auto* a = dense.data() + (tile.row + i) * inner;
                const auto* b = dense.data() + (s.rows + tile.col + j) * inner;
                std::int64_t dot = 0;
                for (int k = 0; k < inner; ++k) {
                    dot += int(a[k]) * int(b[k]);
                    if ((k + 1) % rank == 0)
                        tile.words[k / rank] ^= std::uint32_t(dot);
                }
                tile.cells[i * hash_cols + j] = static_cast<std::int32_t>(dot);
            }
        }
    }
    return selected;
}

std::uint32_t fingerprint(const Samples& samples) {
    std::uint32_t id = 2166136261u;
    for (const auto& t : samples)
        for (const auto word : t.words) id = (id ^ word) * 16777619u;
    return id;
}

void check(cudaError_t result) {
    if (result != cudaSuccess) throw std::runtime_error(cudaGetErrorString(result));
}

template<class T> struct Buffer {
    T* p = nullptr;
    explicit Buffer(std::size_t n) {
        checkpoint();
        check(cudaMalloc(&p, n * sizeof(T)));
    }
    ~Buffer() { if (p) (void)cudaFree(p); }
    Buffer(const Buffer&) = delete;
    Buffer& operator=(const Buffer&) = delete;
};

struct Event {
    cudaEvent_t e{};
    Event() { check(cudaEventCreate(&e)); }
    ~Event() { (void)cudaEventDestroy(e); }
    Event(const Event&) = delete;
    Event& operator=(const Event&) = delete;
};

struct Panel {
    Case spec;
    Samples sampled;
    std::vector<std::uint32_t> reference;
};

struct Inputs {
    const std::int8_t *a, *bt;
    std::uint32_t* out;
};

template<bool Primary>
const void* kernel_address() {
#ifdef NEURO_GB202_STRIPE_PAIR
    return reinterpret_cast<const void*>(
        fullk_kernel_lane<128, 128, 1, false, Primary ? 2 : 3, true, true>);
#else
#ifdef NEURO_GB202_PTXAS_PAIR
    if constexpr (!Primary) return gb202_o1_kernel();
#endif
    return reinterpret_cast<const void*>(
        fullk_kernel_lane<128, 128, 1, false, 2, true, Primary || paired_ptxas>);
#endif
}

template<bool Primary>
void launch(Inputs inputs, Shape s, std::int32_t* final_c = nullptr) {
    checkpoint();
#ifdef NEURO_GB202_STRIPE_PAIR
    const auto* bt = inputs.bt + (s.rows - min_m) * inner;
    void* args[] = {&inputs.a, &bt, &inputs.out, &final_c, &s};
    const dim3 grid = Primary
        ? dim3(s.cols / 128 * 2, s.rows / 256)
        : dim3(3, s.cols / 128, s.rows / 384);
    check(cudaLaunchKernel(kernel_address<Primary>(), grid, dim3(threads), args, 0, nullptr));
#else
    const dim3 grid(s.cols / 128 * 2, s.rows / 256);
#ifdef NEURO_GB202_PTXAS_PAIR
    const auto* bt = inputs.bt + (s.rows - min_m) * inner;
    void* args[] = {&inputs.a, &bt, &inputs.out, &final_c, &s};
    check(cudaLaunchKernel(kernel_address<Primary>(), grid, dim3(threads), args, 0, nullptr));
#else
    fullk_kernel_lane<128, 128, 1, false, 2, true, Primary><<<grid, threads>>>(
        inputs.a, inputs.bt + (s.rows - min_m) * inner, inputs.out, final_c, s);
    check(cudaGetLastError());
#endif
#endif
}

const char* variant(bool primary) {
#ifdef NEURO_GB202_STRIPE_PAIR
    return primary ? "stripe2" : "stripe3";
#else
    if constexpr (paired_ptxas) return primary ? "ptxas_o3" : "ptxas_o1";
    return primary ? "transcript" : "mma_final_xor";
#endif
}

template<bool Primary>
int describe(const cudaDeviceProp& gpu) {
    cudaFuncAttributes f{};
    const auto kernel = kernel_address<Primary>();
    check(cudaFuncGetAttributes(&f, kernel));
    int active = 0;
    check(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&active, kernel, threads, 0));
    require(active > 0 && f.binaryVersion == 120, "requires resident SM120 kernel");
    const int capacity = active * gpu.multiProcessorCount;
    std::cout << R"({"type":"kernel","variant":)" << std::quoted(variant(Primary))
              << R"(,"threads_per_cta":)" << threads << R"(,"num_regs":)" << f.numRegs
              << R"(,"shared_bytes":)" << f.sharedSizeBytes << R"(,"local_bytes":)" << f.localSizeBytes
              << R"(,"binary_version":)" << f.binaryVersion << R"(,"ptx_version":)" << f.ptxVersion
              << R"(,"max_cta_per_sm":)" << active << R"(,"capacity_ctas":)" << capacity << "}\n";
    return capacity;
}

void make_reference(Panel& panel, const std::int8_t* dense, std::uint32_t* out) {
    const auto s = panel.spec.shape;
    panel.reference.resize(tiles(s) * milestones);
    const auto bytes = panel.reference.size() * sizeof(*out);
    check(cudaMemset(out, 0xa5, bytes));
    checkpoint();
    fullk_kernel_staged<<<dim3(s.cols / 64, s.rows / 64), 512>>>(
        dense, dense + s.rows * inner, out, nullptr, s);
    check(cudaGetLastError());
    check(cudaMemcpy(panel.reference.data(), out, bytes, cudaMemcpyDeviceToHost));
    for (const auto& t : panel.sampled) {
        const int index = t.row / hash_rows * (s.cols / hash_cols) + t.col / hash_cols;
        for (int m = 0; m < milestones; ++m)
            require(t.words[m] == panel.reference[m * tiles(s) + index], "dense/CPU XOR mismatch");
    }
}

// One untimed validation with final C and one with the exact timed arguments.
// Use different poison values for reference and candidate to expose omissions.
template<bool Primary>
void verify(const Panel& panel, Inputs inputs, std::int32_t* final_c) {
    const auto s = panel.spec.shape;
    const auto bytes = panel.reference.size() * sizeof(std::uint32_t);
    check(cudaMemset(inputs.out, 0x5a, bytes));
    if (final_c) check(cudaMemset(final_c, 0x5a, s.rows * s.cols * sizeof(*final_c)));
    launch<Primary>(inputs, s, final_c);
    std::vector<std::uint32_t> actual(panel.reference.size());
    check(cudaMemcpy(actual.data(), inputs.out, bytes, cudaMemcpyDeviceToHost));
    for (std::size_t i = 0; i < actual.size(); ++i) {
        const bool written = Primary || paired_ptxas || stripe_pair || i >= actual.size() - tiles(s);
        const auto expected = written ? panel.reference[i] : 0x5a5a5a5au;
        if (actual[i] != expected) throw std::runtime_error(
            std::string(variant(Primary)) + " mismatch at word " + std::to_string(i));
    }
    if (final_c) {
        for (const auto& t : panel.sampled) {
            decltype(t.cells) cells;
            constexpr auto width = hash_cols * sizeof(*final_c);
            check(cudaMemcpy2D(cells.data(), width, final_c + t.row * s.cols + t.col,
                               s.cols * sizeof(*final_c), width, hash_rows, cudaMemcpyDeviceToHost));
            require(cells == t.cells, "packed/CPU final C mismatch");
        }
    }
}

// Match the Linux telemetry collector's clock. Other platforms retain the
// original Unix schema since steady_clock does not specify a shared epoch.
std::int64_t sample_ns() {
#ifdef __linux__
    timespec stamp{};
    require(clock_gettime(CLOCK_MONOTONIC, &stamp) == 0, "CLOCK_MONOTONIC failed");
    return std::int64_t(stamp.tv_sec) * 1000000000 + stamp.tv_nsec;
#else
    using namespace std::chrono;
    return duration_cast<nanoseconds>(system_clock::now().time_since_epoch()).count();
#endif
}

template<bool Primary>
void visit(const Panel& panel, Inputs inputs, const Options& o, int pair, int position,
           int capacity, Event& begin, Event& end) {
    const auto s = panel.spec.shape;
    for (int i = 0; i < 2; ++i) launch<Primary>(inputs, s);
    check(cudaDeviceSynchronize());
    const auto start_ns = sample_ns();
    check(cudaEventRecord(begin.e));
    for (int i = 0; i < o.reps; ++i) launch<Primary>(inputs, s);
    check(cudaEventRecord(end.e));
    check(cudaEventSynchronize(end.e));
    const auto end_ns = sample_ns();
    float ms = 0;
    check(cudaEventElapsedTime(&ms, begin.e, end.e));
    require(ms > 0, "invalid CUDA elapsed time");
    checkpoint();
    const double us = double(ms) * 1000 / o.reps;
    const int ctas = panel.spec.ctas;
    std::cout << R"({"type":"sample","pair":)" << pair << R"(,"position":)" << position
              << R"(,"variant":)" << std::quoted(variant(Primary))
              << R"(,"m":)" << s.rows << R"(,"n":)" << s.cols << R"(,"k":)" << inner
              << R"(,"ctas":)" << ctas << R"(,"waves":)" << (ctas + capacity - 1) / capacity
              << R"(,"last_wave_ctas":)" << 1 + (ctas - 1) % capacity
#ifdef __linux__
              << R"(,"start_monotonic_ns":)" << start_ns << R"(,"end_monotonic_ns":)" << end_ns
#else
              << R"(,"start_unix_ns":)" << start_ns << R"(,"end_unix_ns":)" << end_ns
#endif
              << R"(,"reps":)" << o.reps << R"(,"event_ms":)" << ms
              << R"(,"us_per_panel":)" << us << R"(,"mac_per_panel":)" << macs(s)
              << R"(,"nominal_tmac_s":)" << double(macs(s)) / (us * 1e6) << "}\n";
}

void measure(const Options& o, const Bytes& dense, const Bytes& pa, const Bytes& pb,
             std::vector<Panel>& panels) {
    checkpoint();
    check(cudaSetDevice(o.device));
    cudaDeviceProp gpu{};
    check(cudaGetDeviceProperties(&gpu, o.device));
    require(gpu.major == 12 && gpu.minor == 0, "requires SM120");
    char pci[32]{};
    int driver = 0, runtime = 0;
    check(cudaDeviceGetPCIBusId(pci, sizeof(pci), o.device));
    check(cudaDriverGetVersion(&driver));
    check(cudaRuntimeGetVersion(&runtime));
    std::cout << R"({"type":"device","ordinal":)" << o.device << R"(,"pci_bus_id":)" << std::quoted(pci)
#ifdef __linux__
              << R"(,"sample_clock":"CLOCK_MONOTONIC")"
#endif
              << R"(,"name":)" << std::quoted(gpu.name) << R"(,"sm_count":)" << gpu.multiProcessorCount
              << R"(,"cuda_driver_api":)" << driver << R"(,"cuda_runtime":)" << runtime << "}\n";
    require(kernel_address<true>() != kernel_address<false>(), "duplicate kernel entry");
    const int primary = describe<true>(gpu), secondary = describe<false>(gpu);
    constexpr Shape largest{3072, 6016};
    Buffer<std::int8_t> a(pa.size()), bt(pb.size());
    Buffer<std::uint32_t> out(tiles(largest) * milestones);
    const Inputs inputs{a.p, bt.p, out.p};
    check(cudaMemcpy(a.p, pa.data(), pa.size(), cudaMemcpyHostToDevice));
    check(cudaMemcpy(bt.p, pb.data(), pb.size(), cudaMemcpyHostToDevice));
    {
        Buffer<std::int8_t> plain(dense.size());
        Buffer<std::int32_t> cells(largest.rows * largest.cols);
        check(cudaMemcpy(plain.p, dense.data(), dense.size(), cudaMemcpyHostToDevice));
        for (auto& panel : panels) {
            make_reference(panel, plain.p, out.p);
            verify<false>(panel, inputs, cells.p);
            verify<true>(panel, inputs, cells.p);
            verify<false>(panel, inputs, nullptr);
            verify<true>(panel, inputs, nullptr);
            const auto s = panel.spec.shape;
            std::cout << R"({"type":"verified","m":)" << s.rows << R"(,"n":)" << s.cols
                      << R"(,"transcript_words":)" << panel.reference.size()
                      << ((paired_ptxas || stripe_pair) ?
                          R"(,"second_transcript_words":)" : R"(,"final_xor_words":)")
                      << ((paired_ptxas || stripe_pair) ?
                          panel.reference.size() : std::size_t(tiles(s)))
                      << R"(,"sampled_cells":384})" << std::endl;
        }
    }

    Event begin, end;
    const int count = static_cast<int>(panels.size());
    // The earlier short run drifted before the NVML clock sample changed.
    // Warm both candidates on identical resident data before starting the timer.
    if constexpr (paired_ptxas || stripe_pair) {
        for (int round = 0; round < 8; ++round) {
            for (const auto& panel : panels) {
                for (int i = 0; i < 16; ++i) {
                    launch<true>(inputs, panel.spec.shape);
                    launch<false>(inputs, panel.spec.shape);
                }
                check(cudaDeviceSynchronize());
            }
        }
    }
    for (int pair = 0; pair < o.pairs; ++pair) {
        // Rotate the first shape, alternate ABBA/BAAB, mirror every visit.
        for (int pos = 0; pos < 4 * count; ++pos) {
            const int v = std::min(pos, 4 * count - 1 - pos);
            const auto& panel = panels[(pair + v / 2) % count];
            if ((v + pair) % 2)
                visit<true>(panel, inputs, o, pair, pos, primary, begin, end);
            else
                visit<false>(panel, inputs, o, pair, pos, secondary, begin, end);
        }
        std::cout.flush();
    }
    for (const auto& panel : panels) {
        verify<false>(panel, inputs, nullptr);
        verify<true>(panel, inputs, nullptr);
    }
    check(cudaDeviceSynchronize());
}

void run(const Options& o) {
    deadline = Clock::now() + std::chrono::milliseconds(o.timeout_ms);
    std::vector<Panel> panels;
    for (const Case c : cases) {
        const auto s = c.shape;
        const bool rows_ok = s.rows % 256 == 0
#ifdef NEURO_GB202_STRIPE_PAIR
            && s.rows % 384 == 0
#endif
            ;
        require(s.rows >= min_m && s.rows <= max_m && s.rows + s.cols <= max_total &&
                rows_ok && s.cols % 128 == 0 && s.rows / 128 * (s.cols / 128) == c.ctas &&
                tiles(s) <= tiles({3072, 6016}), "unsafe diagnostic shape");
        const auto name = std::to_string(s.rows) + "x" + std::to_string(s.cols);
        if (o.shape == "all" || o.shape == name) panels.push_back({c, {}, {}});
    }
    require(!panels.empty(), "unknown diagnostic shape");
    const auto dense = dense_input();
    std::cout << std::setprecision(12);
    for (auto& p : panels) {
        checkpoint();
        const auto s = p.spec.shape;
        p.sampled = oracle(dense, s);
        require(fingerprint(p.sampled) == p.spec.expected, "independent CPU input check failed");
        std::cout << R"({"type":"cpu","m":)" << s.rows << R"(,"n":)" << s.cols
                  << R"(,"ctas":)" << p.spec.ctas << R"(,"mac_per_panel":)" << macs(s)
                  << R"(,"fingerprint":)" << p.spec.expected << "}\n";
    }
    const auto pa = pack(dense, false);
    const auto pb = pack(dense, true);
    if (!o.host) measure(o, dense, pa, pb, panels);
    checkpoint();
    std::cout << R"({"type":"complete","gpu_observed":)" << std::boolalpha << !o.host
              << R"(,"samples":)" << (o.host ? 0 : 4 * o.pairs * panels.size()) << "}" << std::endl;
    require(std::cout.good(), "output write failed");
}

} // namespace
} // namespace neuro::fullk

int main(int argc, char** argv) {
    std::signal(SIGINT, neuro::fullk::stop);
    std::signal(SIGTERM, neuro::fullk::stop);
    try {
        neuro::fullk::run(neuro::fullk::options(argc, argv));
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "gb202_probe: " << e.what() << '\n';
        return 1;
    }
}
