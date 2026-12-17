// SPDX-License-Identifier: MIT
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>

namespace neuro::fullk::btprobe {
constexpr Shape field{1536, 5120};
constexpr int rows = field.rows, cols = field.cols;
constexpr int tiles = (rows / hash_rows) * (cols / hash_cols);
constexpr int words = tiles * milestones, cells = rows * cols;
constexpr double macs = double(cells) * inner;
static_assert(words == 1966080 && cells == 7864320 && inner == 4096);

void check(cudaError_t status, int line) {
    if (status != cudaSuccess)
        throw std::runtime_error(std::to_string(line) + " " + cudaGetErrorString(status));
}
#define CK23(x) check((x), __LINE__)

template<class T> struct Device {
    T* p = nullptr;
    explicit Device(int n) { CK23(cudaMalloc(reinterpret_cast<void**>(&p), n * sizeof(T))); }
    Device(const Device&) = delete;
    Device& operator=(const Device&) = delete;
    ~Device() { if (p) cudaFree(p); }
};
struct Event {
    cudaEvent_t e = nullptr;
    Event() { CK23(cudaEventCreate(&e)); }
    Event(const Event&) = delete;
    Event& operator=(const Event&) = delete;
    ~Event() { if (e) cudaEventDestroy(e); }
};

template<class T> void compare(const T* expected, const T* got, int n, int mode, const char* part) {
    for (int i = 0; i < n; ++i) {
        if (expected[i] == got[i]) continue;
        std::fprintf(stderr, "mismatch mode=%d %s[%d] expected=%08x actual=%08x\n", mode, part, i,
                     unsigned(expected[i]), unsigned(got[i]));
        throw std::runtime_error("exact comparison failed");
    }
}

// Independent signed, row-major CPU checks for all K128 boundaries in four
// complete tiles, including the first and last. Dense GPU is the full reference.
void spot(const std::int8_t* a, const std::int8_t* bt, const std::uint32_t* h, const std::int32_t* c) {
    for (const int tile : {0, 1571, 39693, tiles - 1}) {
        const int row = tile / (cols / hash_cols) * hash_rows;
        const int col = tile % (cols / hash_cols) * hash_cols;
        std::int32_t acc[hash_rows][hash_cols]{};
        for (int m = 0; m < milestones; ++m) {
            std::uint32_t fold = 0;
            for (int i = 0; i < hash_rows; ++i) {
                for (int j = 0; j < hash_cols; ++j) {
                    auto& d = acc[i][j];
                    for (int k = m * rank; k < (m + 1) * rank; ++k)
                        d += int(a[(row + i) * inner + k]) * int(bt[(col + j) * inner + k]);
                    fold ^= std::uint32_t(d);
                    if (m == milestones - 1 && d != c[(row + i) * cols + col + j])
                        throw std::runtime_error("dense C differs from CPU at tile " + std::to_string(tile));
                }
            }
            if (fold != h[m * tiles + tile])
                throw std::runtime_error("dense transcript differs from CPU at tile " + std::to_string(tile));
        }
    }
}

void pack(std::int8_t* device, const std::int8_t* dense, int n, bool is_a) {
    std::vector<std::int8_t> v(n * inner);
    for (int p = 0; p < n; ++p) {
        const int row = is_a ? compact::a_row(p) : compact::bt_row(p);
        for (int k = 0; k < inner; k += 16)
            std::copy_n(dense + row * inner + k, 16, v.data() + compact::offset(p, k));
    }
    CK23(cudaMemcpy(device, v.data(), v.size(), cudaMemcpyHostToDevice));
}

template<class Kernel> void attributes(int mode, Kernel kernel) {
    cudaFuncAttributes attr{};
    int active = 0;
    CK23(cudaFuncGetAttributes(&attr, kernel));
    CK23(cudaOccupancyMaxActiveBlocksPerMultiprocessor(&active, kernel, 128, 0));
    std::printf("attributes mode=%d regs=%d local_bytes=%zu shared_bytes=%zu blocks_per_sm=%d\n",
                mode, attr.numRegs, attr.localSizeBytes, attr.sharedSizeBytes, active);
}

long long now_ns() {
    using namespace std::chrono;
    return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
}
