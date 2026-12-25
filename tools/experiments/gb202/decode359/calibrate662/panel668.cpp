// CPU contract checks for the pinned Bt transfer. Use test_panel668.py.
// Only the two generated includes contain production logic. No launch,
// scan, fusion, GEMM or accounting interface is available to this unit.
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <exception>
#include <iostream>
#include <mutex>
#include <stdexcept>
#include <string>
#include <vector>

#if defined(NEURO_BTVIEW41) || !defined(NEURO_PANEL657) || !defined(NEURO_WARM624)
#error "Expected the PANEL657 fallback configuration"
#endif

namespace neuro::host {
using cudaError_t = int;
using cudaStream_t = int*;
constexpr int cudaSuccess = 0, cudaMemcpyHostToDevice = 1;
constexpr std::size_t bytes = 5120u * 4096;
constexpr std::uint64_t current = 73;
int stream;
std::int8_t target, raw_signal;

void require(bool ok, const std::string& reason) {
    if (!ok) throw std::logic_error(reason);
}

enum class Fault { none, attributes, short_copy, pack, short_pack, h2d, signal, sync, drain };
Fault fault;
std::string calls;
bool alive, valid;
const std::int8_t* packed;

namespace fullk {
struct Shape { int rows = 1536, cols = 5120; };
struct Input {
    Shape shape;
    bool device_fuse_a = true, device_jackpot = true;
    std::vector<int> signal_rows{0};
    std::vector<std::int8_t> bt;
    std::vector<std::int8_t> signal_a = std::vector<std::int8_t>(4096, 11);
    std::uint64_t signal_stamp = 42;
    int changed_row = 0, signal_attempt = 0;
    std::uint64_t bt_resident_stamp = current;
};
constexpr int inner = 4096;
std::size_t transcript_words(const Shape&) { return 31; }
int compact_fullk_attributes657() { calls += 'F'; return fault == Fault::attributes; }
}

struct Resident {
    bool sparse = true;
    std::int8_t* bt = &target;
    std::int8_t* signal = &raw_signal;
    std::uint64_t signal_stamp = 0;
    int signal_attempt = 0;
    cudaStream_t stream = &neuro::host::stream;
    std::uint64_t bt_stamp = 0;
};
struct Cache { std::mutex mutex; Resident resident; };
Cache& cache() { static Cache state; return state; }
void select_device(int device) { require(device == 0, "device"); calls += 'V'; }
void ensure_resident(Resident& r, int device, const fullk::Shape& s,
                     std::size_t a, std::size_t b, std::size_t words,
                     std::size_t final_count, bool sparse) {
    require(&r == &cache().resident && device == 0 && sparse && s.rows == 1536 &&
            s.cols == 5120 && a == 1536u * 4096 && b == bytes &&
            words == fullk::transcript_words(s) && !final_count, "reservation");
    calls += 'R';
}
int compact_noise_attributes657() { calls += 'N'; return 0; }
int compact_scan_attributes657() { calls += 'J'; return 0; }
struct Uploads {
    std::vector<std::int8_t> bt_fallback;
    Uploads() { alive = true; }
    ~Uploads() {
        valid &= alive && cache().resident.bt_stamp ==
            (std::uncaught_exceptions() ? 0u : current);
        alive = false;
        calls += 'X';
    }
};
namespace pearl {
void copy_cached_noisy_bt(std::uint64_t stamp, std::vector<std::int8_t>& out) {
    calls += 'C';
    if (stamp != current) throw std::invalid_argument("stale source");
    out.assign(bytes - (fault == Fault::short_copy), 5);
}
}
void pack_compact_bt(Uploads& u, const std::int8_t* source, int columns) {
    calls += 'P';
    auto& b = u.bt_fallback;
    require(alive && columns == 5120 && source == b.data() && b.size() == bytes &&
            b.front() == 5 && b.back() == 5 && !cache().resident.bt_stamp, "pack input");
    if (fault == Fault::pack) throw std::runtime_error("pack failed");
    if (fault == Fault::short_pack) b.pop_back();
    b.front() = 9;
    b.back() = -9;
    packed = b.data();
}
const char* cudaGetErrorString(int code) { return code == 2 ? "drain" : "fault"; }
int cudaMemcpyAsync(void* dst, const void* src, std::size_t count, int kind, cudaStream_t s) {
    if (dst == &raw_signal) {
        calls += 'A';
        require(alive && count == 4096 && kind == cudaMemcpyHostToDevice &&
                s == &stream && !cache().resident.signal_stamp && !cache().resident.bt_stamp &&
                static_cast<const std::int8_t*>(src)[4095] == 11, "first row");
        return fault == Fault::signal;
    }
    calls += 'H';
    require(alive && dst == &target && src == packed && count == bytes &&
            kind == cudaMemcpyHostToDevice && s == &stream && !cache().resident.bt_stamp &&
            packed[0] == 9 && packed[bytes-1] == -9, "transfer arguments");
    return fault == Fault::h2d;
}
int cudaStreamSynchronize(cudaStream_t s) {
    const bool cleanup = std::uncaught_exceptions() != 0;
    calls += cleanup ? 'D' : 'S';
    valid &= alive && s == &stream && !cache().resident.bt_stamp && !cache().resident.signal_stamp;
    if (cleanup) return fault == Fault::drain ? 2 : 0;
    return fault == Fault::sync || fault == Fault::drain;
}

#include "stage.inc"

void admit(const fullk::Input& input) {
    const auto& resident = cache().resident;
#include "guard.inc"
}

template<class Error = std::runtime_error, class F>
void rejects(F fn, const std::string& expected) {
    try { fn(); }
    catch (const Error& e) { require(e.what() == expected, e.what()); return; }
    throw std::logic_error("unexpected acceptance for " + expected);
}

void reset(Fault f = Fault::none) {
    cache().resident = Resident{};
    calls.clear();
    fault = f;
    packed = nullptr;
    valid = true;
}
void verify(const std::string& expected, std::uint64_t stamp = 0) {
    require(calls == expected, "expected " + expected + ", got " + calls);
    require(cache().resident.signal_stamp == (stamp ? 42u : 0u), "bad signal stamp");
    require(!alive && valid && cache().resident.bt_stamp == stamp, "stamp or buffer lifetime");
}
void denied(const fullk::Input& input) {
    rejects([&] { admit(input); }, "prepared compact Bt no longer current");
}
template<class Error = std::runtime_error>
void fails(Fault f, const std::string& trace, const std::string& error,
           const fullk::Input& input = {}) {
    reset(f);
    rejects<Error>([&] { prepare_compact_device(input, 0); }, error);
    denied(input);
    denied(fullk::Input{});
    verify(trace);
}

void test() {
    HostLatencyWork661 w{};
    HostLatency661 out{};
    w.entry_ns = 100;
    w.first_issue_ns = 120;
    w.last_sync_end_ns = 220;
    w.wait_ns = 50;
    w.panel_ns = 37;
    w.index_copy_ns = 13;
    w.exit_ns = 230;
    publish_host_latency661(w, out);
    require(out.valid && out.total_ns == 130 && out.setup_ns == 20 && out.submit_ns == 50 &&
            out.wait_ns == 50 && out.return_ns == 10 && out.panel_ns == 37 &&
            out.index_copy_ns == 13, "wrong partition");
    for (auto v : {0, 1, 2, 3, 4}) {
        auto wrong = w;
        if (v == 0) ++wrong.index_copy_ns;
        if (v == 1) wrong.exit_ns = 219;
        if (v == 2) wrong.wait_ns = 101;
        if (v == 3) wrong.first_issue_ns = 90;
        if (v == 4) wrong.last_sync_end_ns = 0;
        publish_host_latency661(wrong, out);
        require(!out.valid && out.total_ns == 0, "stale or invalid latency accepted");
    }
    std::cout << "PASS latency partition, invalid timestamps and excess subsets\n";
    calls.reserve(64);
    fullk::Input input, missing, stale, direct;
    missing.bt_resident_stamp = 0;
    ++stale.bt_resident_stamp;
    direct.bt.push_back(1);
    fails<std::invalid_argument>(Fault::none, "", "expected the isolated compact fixture", missing);
    fails<std::invalid_argument>(Fault::none, "", "expected the isolated compact fixture", direct);
    fails<std::invalid_argument>(Fault::none, "VRNFJCX", "stale source", stale);
    fails<std::invalid_argument>(Fault::short_copy, "VRNFJCX", "cached noisy Bt does not match the bounded shape");
    std::cout << "PASS missing and stale stamps, explicit Bt and short cached input\n";
    fails(Fault::attributes, "VRNF", "compact full-K attributes: fault");
    fails(Fault::pack, "VRNFJCPX", "pack failed");
    fails(Fault::short_pack, "VRNFJCPX", "invalid packed Bt panel");
    std::cout << "PASS attribute and pack faults block H2D and admission\n";
    fails(Fault::h2d, "VRNFJCPHDX", "stage compact Bt: fault");
    fails(Fault::signal, "VRNFJCPHADX", "stage initial signal row: fault");
    auto bad = input;
    ++bad.signal_attempt;
    fails<std::invalid_argument>(Fault::none, "VRNFJCPX", "expected the first sparse mutation", bad);
    bad = input;
    bad.signal_a.pop_back();
    fails<std::invalid_argument>(Fault::none, "VRNFJCPX", "expected the first sparse mutation", bad);
    fails(Fault::sync, "VRNFJCPHASDX", "finish compact Bt staging: fault");
    fails(Fault::drain, "VRNFJCPHASDX", "finish compact Bt staging: fault");
    std::cout << "PASS transfer, sync and cleanup faults preserve first error and zero stamp\n";
    reset();
    denied(input);
    prepare_compact_device(input, 0);
    verify("VRNFJCPHASX", current);
    admit(input);
    bad = input;
    ++bad.signal_stamp;
    rejects([&] { admit(bad); }, "prepared mutation no longer current");
    bad = input;
    ++bad.signal_attempt;
    rejects([&] { admit(bad); }, "prepared mutation no longer current");
    denied(missing);
    denied(stale);
    denied(direct);
    verify("VRNFJCPHASX", current);
    for (const auto& next : {input, stale}) {
        calls.clear();
        rejects([&] { prepare_compact_device(next, 0); }, "invalid initial Bt reservation");
        verify("VR", current);
    }
    std::cout << "PASS stage only, stamp after sync, current admission and duplicate staging refusal\n";
}
}
int main() {
    try { neuro::host::test(); }
    catch (const std::exception& e) { std::cerr << "FAIL " << e.what() << '\n'; return 1; }
}
