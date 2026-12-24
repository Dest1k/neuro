// SPDX-License-Identifier: MIT
// Isolated Linux/libstdc++ test. The production translation unit stays intact.
#include "format.hpp"
#include "frame.hpp"
#include "neuro/inference_gate.hpp"

#include <algorithm>
#include <climits>
#include <ctime>
#include <iomanip>
#include <iostream>
#include <locale>
#include <mutex>
#include <stdexcept>
#include <tuple>
#include <utility>

using Clock = std::chrono::steady_clock;
static_assert(std::is_same_v<Clock::duration, std::chrono::nanoseconds>);
static bool fixed_clock = true;
static std::int64_t stamp;
extern "C" Clock::time_point __real__ZNSt6chrono3_V212steady_clock3nowEv() noexcept;
extern "C" Clock::time_point __wrap__ZNSt6chrono3_V212steady_clock3nowEv() noexcept {
    return fixed_clock ? Clock::time_point(Clock::duration(stamp))
                       : __real__ZNSt6chrono3_V212steady_clock3nowEv();
}

static void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

// Single-thread comparison with the same sample order and an uncontended lock.
static bool candidate(std::ostream& out, const std::atomic<std::uint64_t>& tiles,
                      const std::atomic<int>& duty) {
    static std::mutex lock;
    const std::lock_guard<std::mutex> guard(lock);
    auto completed = tiles.load();
    auto now = Clock::now().time_since_epoch().count();
    return fast361(out, now, completed, duty.load());
}

enum Fault { ok, short_write, missing_lf, failed_sync, thrown, prefailed };

struct Sink : std::streambuf {
    Fault fault;
    std::string bytes;
    int flushes = 0;
    explicit Sink(Fault mode = ok) : fault(mode) { bytes.reserve(128); }

    std::streamsize xsputn(const char* data, std::streamsize n) override {
        if (fault == thrown) throw std::runtime_error("writer");
        if (fault == short_write && n) --n;
        bytes.append(data, n);
        return n;
    }
    int_type overflow(int_type c) override {
        if (fault == missing_lf && c == '\n') return traits_type::eof();
        bytes.push_back(traits_type::to_char_type(c));
        return c;
    }
    int sync() override {
        ++flushes;
        return fault == failed_sync ? -1 : 0;
    }
};

struct Grouping : std::numpunct<char> {
    std::string do_grouping() const override { return "\3"; }
    char do_thousands_sep() const override { return '_'; }
};

static auto capture(decltype(&candidate) writer, std::uint64_t count, int duty, Fault fault,
                    int width, std::ios::fmtflags alignment, bool exceptions) {
    Sink sink(fault);
    std::ostream out(&sink);
    static const std::locale locale(std::locale::classic(), new Grouping);
    out.imbue(locale);
    out << std::hex << std::showbase << std::setw(width) << std::setfill('*');
    out.setf(alignment, std::ios::adjustfield);
    auto flags = out.flags();
    if (fault == prefailed) out.setstate(std::ios::failbit);
    else if (exceptions) out.exceptions(std::ios::badbit | std::ios::failbit);
    int status;
    try { status = writer(out, count, duty); }
    catch (const std::ios_base::failure&) { status = 2; }
    catch (const std::runtime_error&) { status = 3; }
    check(out.getloc() == locale && out.flags() == flags && out.fill() == '*', "stream state");
    if (fault == ok) {
        check(status == 1 && sink.flushes == 1 && out.width() == 0, "flush");
        check(sink.bytes.back() == '\n' && std::count(sink.bytes.begin(), sink.bytes.end(), '\n') == 1,
              "line ending");
        if (!width)
            check(sink.bytes == "NPROG1 " + std::to_string(stamp) + " " + std::to_string(count)
                                + " " + std::to_string(duty) + "\n", "line bytes");
    } else {
        check(status != 1 && out.fail(), "failure hidden");
    }
    return std::make_tuple(sink.bytes, sink.flushes, status, out.rdstate(), out.width());
}

static void test_output() {
    int cases = 0;
    const std::int64_t times[] = {INT64_MIN, -1, 0, 1, 999999999999999LL, INT64_MAX};
    const std::uint64_t counts[] = {0, 1, 9, 10, UINT64_MAX};
    for (auto ts : times)
    for (auto count : counts)
    for (int duty : {INT_MIN, -1, 0, 1, 1000, INT_MAX})
    for (int width : {0, 8, 86})
    for (auto align : {std::ios::left, std::ios::right, std::ios::internal})
    for (auto fault : {ok, short_write, missing_lf, failed_sync, thrown, prefailed})
    for (bool mask : {false, true}) {
        if (mask && fault == prefailed) continue;
        stamp = ts;
        auto reference = capture(neuro::host::write_progress_sample, count, duty, fault, width, align, mask);
        check(capture(candidate, count, duty, fault, width, align, mask) == reference, "different output");
        ++cases;
    }
    std::cout << "progress_cases=" << cases << '\n';
}

template<class T, class = void> struct can_view : std::false_type {};
template<class T> struct can_view<T, std::void_t<decltype(std::declval<T>().view())>> : std::true_type {};
static_assert(!can_view<Frame362&&>::value && !can_view<const Frame362&&>::value);
static_assert(std::is_nothrow_copy_constructible_v<Frame362> &&
              std::is_nothrow_move_assignable_v<Frame362>);

static void test_frames() {
    Frame362 f;
    check(f.empty() && f.view().empty(), "empty");
    std::string data(100, '\0');
    for (unsigned i = 0; i < data.size(); ++i) data[i] = static_cast<char>(i * 131);
    data[1] = '\n';
    std::string_view input(data);
    unsigned subranges = 0;
    for (unsigned n = 1; n <= 99; ++n) {
        auto payload = input.substr(0, n);
        check(f.assign(payload) && f.view() == payload, "binary frame");
        Frame362 copy(f), assigned;
        assigned = f;
        f.clear();
        check(copy.view() == payload && assigned.view() == payload, "independent");
        Frame362 moved(std::move(copy));
        f = std::move(assigned);
        check(f.view() == payload && moved.view() == payload && copy.empty() && assigned.empty(), "move");
        for (unsigned begin = 0; begin < n; ++begin) {
            Frame362 part(f);
            check(part.assign(part.view().substr(begin)) && part.view() == payload.substr(begin),
                  "self-overlap");
            ++subranges;
        }
    }
    check(!f.assign(input) && f.empty(), "oversize");
    check(f.assign("x") && !f.assign({}) && f.empty(), "zero length");
    std::cout << "binary_lengths=99 self_subranges=" << subranges << '\n';
}

static std::int64_t cpu_ns() {
    timespec t{};
    check(clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) == 0, "clock");
    return t.tv_sec * 1000000000LL + t.tv_nsec;
}

static double progress_time(decltype(&candidate) writer, int loops) {
    Sink sink;
    std::ostream out(&sink);
    std::atomic<std::uint64_t> count{1234567890123ULL};
    std::atomic<int> duty{1000};
    const auto start = cpu_ns();
    for (int i = 0; i < loops; ++i) {
        sink.bytes.clear();
        check(writer(out, count, duty), "benchmark write");
    }
    const auto elapsed = cpu_ns() - start;
    check(sink.flushes == loops, "benchmark flush");
    return double(elapsed) / loops;
}

template<class T> static double copy_time(const T& frame, int loops) {
    const auto start = cpu_ns();
    for (int i = 0; i < loops; ++i) {
        T copy(frame);
        // Materialize the owning result, including the bytes, without timing a parser.
        asm volatile("" : : "r"(&copy) : "memory");
    }
    return double(cpu_ns() - start) / loops;
}

int main(int argc, char** argv) {
    test_output();
    test_frames();
    if (argc == 1) return 0;
    check(argc == 2 && std::string_view(argv[1]) == "--bench", "use --bench");
    stamp = 1234567890123456LL;
    std::cout << std::fixed << std::setprecision(2)
              << "round,order,progress_ns,fast361_ns,fixed_ref_ns,fixed_fast_ns,string15_ns,frame15_ns,"
                 "string42_ns,frame42_ns,string99_ns,frame99_ns\n";
    for (int round = 0; round <= 8; ++round) {
        const bool reverse = round % 2 == 0;
        constexpr int writes = 50000, copies = 1000000;
        auto ref = neuro::host::write_progress_sample;
        if (round) std::cout << round << (reverse ? ",BA" : ",AB");
        for (bool fixed : {false, true}) {
            fixed_clock = fixed;
            auto first = progress_time(reverse ? candidate : ref, writes);
            auto second = progress_time(reverse ? ref : candidate, writes);
            if (round) std::cout << ',' << (reverse ? second : first) << ',' << (reverse ? first : second);
        }
        for (int length : {15, 42, 99}) {
            std::string value(length, 'x');
            Frame362 frame;
            check(frame.assign(value), "benchmark setup");
            auto first = reverse ? copy_time(frame, copies) : copy_time(value, copies);
            auto second = reverse ? copy_time(value, copies) : copy_time(frame, copies);
            if (round) std::cout << ',' << (reverse ? second : first) << ',' << (reverse ? first : second);
        }
        if (round) std::cout << '\n';
    }
}
