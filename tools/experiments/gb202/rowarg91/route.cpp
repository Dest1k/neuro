// SPDX-License-Identifier: MIT
// Test enqueue_panel in a CPU-only translation unit. Record, never execute, device work.
#include "mining_cuda.cu"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#ifdef NDEBUG
#error Enable assertions for the routing test
#endif

namespace {
std::string log91;
bool fail;
std::int8_t slots[64 * 4096], staging[4096], bt[16];
const auto stream91 = reinterpret_cast<cudaStream_t>(slots);
const neuro::fullk::Input* current;
}

extern "C" cudaError_t cudaMemcpyAsync(void* dst, const void* src, size_t n,
                                        cudaMemcpyKind kind, cudaStream_t stream) {
    assert(src && dst && stream == stream91 && kind == cudaMemcpyHostToDevice);
    if (dst == bt) {
        assert(n == 5120 * 4096);
        log91 += 'B';
    } else {
        assert(n == 4096 || n == current->signal_rows.size() * 4096);
        log91 += 'H';
    }
    return cudaSuccess;
}
extern "C" cudaError_t cudaMemsetAsync(void*, int, size_t, cudaStream_t) { std::abort(); }
extern "C" const char* cudaGetErrorString(cudaError_t) { return "injected"; }
extern "C" cudaError_t cudaEventRecord(cudaEvent_t, cudaStream_t) { std::abort(); }

namespace neuro::host {
void set_compute_release_hook(ComputeReleaseHook) noexcept {}
}
namespace neuro::pearl {
void copy_cached_signal(std::uint64_t stamp, std::uint32_t i, std::vector<std::int8_t>& out) {
    assert(stamp == current->signal_stamp && i == current->signal_attempt);
    log91 += 'R';
    out.resize(1536 * 4096);
}
void copy_cached_noisy_bt(std::uint64_t, std::vector<std::int8_t>&) { std::abort(); }
}
namespace neuro::fullk {
cudaError_t launch_fullk(const std::int8_t*, const std::int8_t*, std::uint32_t*, std::int32_t*,
                         Shape, cudaStream_t) { std::abort(); }
cudaError_t launch_packed_fullk(const std::int8_t*, const std::int8_t*, std::uint32_t*, std::int32_t*,
                                Shape, cudaStream_t s) {
    assert(s == stream91);
    log91 += 'G';
    return cudaSuccess;
}
}
cudaError_t launch_fuse_noisy_a(const std::int8_t*, const std::uint8_t*, const std::uint8_t*, int, int,
                                int, std::uint32_t*, std::int8_t*, std::int8_t*, cudaStream_t s,
                                const CompactRows* map, bool packed, const JackpotScan* previous) {
    assert(packed && map && s == stream91);
    log91 += previous ? 'P' : 'F';
    return cudaSuccess;
}
cudaError_t launch_fuse_noisy_a_rowarg(std::int8_t* signal, const std::uint8_t*, const std::uint8_t*,
                                       int rows, int inner, int rank, std::uint32_t*, std::int8_t*,
                                       std::int8_t*, cudaStream_t s, const CompactRows* map,
                                       const std::int8_t* data, std::size_t n, int i, int changed) {
    assert(signal == slots && s == stream91 && data == current->signal_a.data() && n == 4096);
    assert(rows == 1536 && inner == 4096 && rank == 128 && current->shape.cols == 5120);
    assert(map && map->slot[changed] == i + 1 && changed == current->changed_row);
    assert(i >= 1 && i <= 63 && unsigned(i) == current->signal_attempt);
    log91 += 'A';
    return fail ? cudaErrorInvalidConfiguration : cudaSuccess;
}

int main() {
    using namespace neuro::host;
    unsigned cases = 0;
    for (auto mode : {"direct", "replay", "first", "batch", "previous", "initial", "lost", "gap", "full",
                      "empty", "same", "other", "failed", "reload_bt", "final"}) {
        const std::string m(mode);
        neuro::fullk::Input in{};
        in.shape = {1536, m == "other" ? 6016 : 5120};
        in.device_fuse_a = in.device_jackpot = true;
        in.signal_stamp = 77;
        in.bt_resident_stamp = 23;
        in.signal_attempt = m == "initial" ? 0 : m == "final" ? 63 : 2;
        in.signal_rows.assign(in.signal_attempt + 1, 638);
        in.changed_row = 638;
        in.signal_a.resize(m == "full" ? 1536 * 4096 : m == "empty" ? 0 : 4096);
        if (m == "reload_bt") in.bt.resize(5120 * 4096);
        validate_panel(in, 0);
        current = &in;
        Resident r{};
        r.stream = stream91;
        r.signal = slots;
        r.sparse = true;
        r.signal_stamp = m == "lost" || m == "initial" ? 0 : 77;
        r.signal_attempt = m == "same" ? 2 : m == "gap" ? 0 : m == "final" ? 62 : 1;
        r.bt_stamp = m == "reload_bt" ? 22 : 23;
        r.bt = bt;
        Uploads uploads;
        JackpotScan prior{};
        log91.clear();
        fail = m == "failed";
        try {
            if (m == "first") enqueue_panel(r, in, uploads, staging);
            else if (m == "batch") enqueue_panel(r, in, uploads, staging, &prior);
            else if (m == "previous") enqueue_panel(r, in, uploads, nullptr, &prior, nullptr, true);
            else if (m == "replay") enqueue_panel(r, in, uploads);
            else enqueue_panel(r, in, uploads, nullptr, nullptr, nullptr, true);
            assert(!fail && r.signal_attempt == in.signal_attempt);
        } catch (const std::runtime_error& ex) {
            assert(fail && r.signal_attempt == 1 && std::strstr(ex.what(), "injected"));
        }
        const char* expected = fail ? "A" : m == "same" ? "FG" :
            m == "direct" || m == "final" ? "AG" : m == "reload_bt" ? "ABG" :
            m == "lost" || m == "gap" || m == "empty" ? "RHFG" :
            m == "batch" || m == "previous" ? "HPG" : "HFG";
        assert(log91 == expected);
        ++cases;
    }
    std::printf("PASS %u host routing cases, no GPU\n", cases);
}
