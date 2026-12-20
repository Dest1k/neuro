// SPDX-License-Identifier: MIT
// CPU-only control-flow test. No CUDA runtime or timing measurements.
#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <iterator>
#include <sstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

using cudaEvent_t = int;
constexpr int cudaErrorInvalidValue = 1, cudaMemcpyDeviceToHost = 1, cudaMemcpyHostToDevice = 2;
constexpr int PEARL_SEED_LABEL_A = 1;
namespace neuro::fullk { constexpr int inner = 4096, rank = 128; }
struct CompactRows { std::uint8_t slot[1536]{}; };
struct Sample {
    std::vector<int> mutation_rows;
    std::vector<std::int8_t> signal_a;
    struct { std::vector<std::int8_t> a; } noisy;
    std::vector<unsigned char> a_noise_seed;
};
static std::string mode;
static int attempt, target, calls, handles, events, resets, invalid, normal, warm, remapped;
static bool timed, synchronized;
static CompactRows original;
static int last_row;

static Sample prepare(int rows, int cols, int index) {
    assert(!timed && rows == 1536 && cols == 5120);
    attempt = index;
    Sample s;
    s.signal_a.resize(rows * 4096);
    s.noisy.a.resize(rows * 4096, 3);
    s.a_noise_seed.resize(32);
    original = {};
    for (int i = 0; i <= index; ++i) {
        int row;
        assert(std::cin >> row && row >= 0 && row < rows);
        s.mutation_rows.push_back(row);
        original.slot[row] = i + 1;
        last_row = row;
    }
    return s;
}

static void pearl_build_perm_pairs_a(const unsigned char*, int, int, std::uint32_t*) {}
static void check_cuda(int error, const char* op) { if (error) throw std::runtime_error(op); }
template<class T> T* device_alloc(std::size_t n) {
    assert(!timed);
    return static_cast<T*>(std::calloc(n, sizeof(T)));
}
static void cudaFree(void* p) { std::free(p); }
static int cudaMemcpy(void* dst, const void* src, std::size_t n, int) {
    assert(!timed);
    std::memcpy(dst, src, n);
    return 0;
}
static int cudaMemset(void* dst, int v, std::size_t n) {
    assert(!timed);
    std::memset(dst, v, n);
    return 0;
}
static int cudaMemsetAsync(void* dst, int v, std::size_t n, void*) {
    assert(warm == 1 && !events && attempt == target);
    if (++resets == 1) assert(v == 0xa5 && n == 1536 * 4096);
    else assert(resets == 2 && v == 0xff && n == 2 * 4096 * sizeof(unsigned));
    return cudaMemset(dst, v, n);
}
static int cudaStreamSynchronize(void*) {
    assert(resets == 2 && !events);
    synchronized = true;
    return 0;
}
static int cudaEventCreate(int* e) {
    assert(!timed && synchronized);
    if (mode == "create" && handles == 1) return 1;
    *e = ++handles;
    return 0;
}
static int cudaEventRecord(int e, void*) {
    assert(e == ++events && handles == 2 && attempt == target);
    timed = e == 1;
    return 0;
}
static int cudaEventSynchronize(int e) {
    assert(!timed && e == 2 && calls == 64);
    return 0;
}
static int cudaEventElapsedTime(float* ms, int a, int b) {
    assert(a == 1 && b == 2 && calls == 64);
    *ms = mode == "zero" ? 0 : mode == "nan" ? NAN : 1;
    return 0;
}
static void cudaEventDestroy(int) { --handles; }

static int launch_fuse_noisy_a(void*, const void*, int, int rows, int inner, int,
                               std::uint32_t* pairs, void*, void* noisy, void*,
                               CompactRows* map, bool packed) {
    if (map->slot[1535] == 65) {
        assert(attempt == 7 && !timed && packed == (invalid == 1));
        ++invalid;
        return cudaErrorInvalidValue;
    }
    CompactRows expected = original;
    if (timed) {
        assert(attempt == target && packed && warm == 1);
        if (++calls == 8 && mode == "launch") return 1;
    } else if (attempt == 7 && map->slot[last_row] == 64) {
        expected.slot[last_row] = 64;
        assert(packed == (remapped == 1));
        ++remapped;
    } else if (normal == (attempt == 7 ? 4 : 6) && attempt == target) {
        assert(packed && !events);
        ++warm;
    } else {
        assert(packed == (normal % 2 == 1));
        assert(attempt == (normal < 2 ? 0 : normal < 4 ? 7 : 63));
        ++normal;
    }
    assert(std::equal(std::begin(map->slot), std::end(map->slot), std::begin(expected.slot)));
    if (packed && !(timed && mode == "pairs")) std::memset(pairs, 0, 2 * inner);
    if (timed && mode == "tail") pairs[2 * inner - 1] = 0;
    if (!(timed && mode == "output")) std::memset(noisy, 3, rows * inner);
    return 0;
}
static int check_shape(int, int, int, int, bool = false) { return 0; }

#include "probe.inc"

int main(int argc, char** argv) {
    assert(argc == 3);
    mode = argv[1];
    target = std::stoi(argv[2]);
    try {
        std::ostringstream report;
        const int status = exercise(mode != "plain", report);
        assert(!handles && !timed && normal == 6 && invalid == 2 && remapped == 2);
        if (mode == "plain") assert(!warm && !events && !calls);
        else assert(warm == 1 && events == 2 && calls == 64);
        auto json = report.str();
        if (mode == "plain") {
            assert(json.empty());
            return status;
        }
        const std::string flag = "\"gpu_execution_observed\":true";
        json.replace(json.find(flag), flag.size(), "\"cpu_control_fixture\":true");
        std::cout << json;
        return status;
    } catch (const std::runtime_error& error) {
        assert(handles == 0);
        std::cerr << error.what();
        return 2;
    }
}
