// SPDX-License-Identifier: MIT
// Compare the compact NDRAIN1/NDRAIN2 formatting with ack.txt and benchmark it.
#include "drainformat461.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <ctime>
#include <iomanip>
#include <iostream>
#include <limits>
#include <locale>
#include <stdexcept>
#include <string>
#include <string_view>
#include <tuple>
#include <utility>
#include <vector>

static void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

static bool write_locked(std::ostream& out, const std::string& line) {
    out << line << '\n' << std::flush;
    return bool(out);
}

static std::string line1(std::int64_t sequence, std::int64_t seen,
                         std::int64_t admitted, std::int64_t submit,
                         std::int64_t done, std::int64_t ack) {
    return "NDRAIN1 " + std::to_string(sequence) + " "
        + std::to_string(seen) + " " + std::to_string(admitted) + " "
        + std::to_string(submit) + " " + std::to_string(done) + " "
        + std::to_string(ack);
}

static std::string line2(std::int64_t sequence, std::int64_t seen,
                         std::int64_t admitted, std::int64_t submit,
                         std::int64_t done, std::int64_t ack,
                         std::uint64_t completed,
                         const std::string& generation) {
    std::string line = "NDRAIN2 " + std::to_string(sequence) + " "
        + std::to_string(seen) + " " + std::to_string(admitted) + " "
        + std::to_string(submit) + " " + std::to_string(done) + " "
        + std::to_string(ack);
    line += " " + std::to_string(completed) + " " + generation;
    return line;
}

static bool reference1(std::ostream& out, std::int64_t sequence,
                       std::int64_t seen, std::int64_t admitted,
                       std::int64_t submit, std::int64_t done,
                       std::int64_t ack) {
    return write_locked(
        out, line1(sequence, seen, admitted, submit, done, ack));
}

static bool reference2(std::ostream& out, std::int64_t sequence,
                       std::int64_t seen, std::int64_t admitted,
                       std::int64_t submit, std::int64_t done,
                       std::int64_t ack, std::uint64_t completed,
                       const std::string& generation) {
    return write_locked(
        out,
        line2(sequence, seen, admitted, submit, done, ack,
              completed, generation));
}

enum Fault { ok, short_write, missing_lf, failed_sync, thrown, prefailed };

struct Sink : std::streambuf {
    Fault fault;
    std::string bytes;
    int flushes = 0;

    explicit Sink(Fault mode = ok) : fault(mode) { bytes.reserve(256); }

    std::streamsize xsputn(const char* data, std::streamsize n) override {
        if (fault == thrown) throw std::runtime_error("writer");
        if (fault == short_write && n) --n;
        bytes.append(data, n);
        return n;
    }

    int_type overflow(int_type c) override {
        if (fault == missing_lf && c == '\n') return traits_type::eof();
        if (traits_type::eq_int_type(c, traits_type::eof())) {
            return traits_type::not_eof(c);
        }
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

template <class Writer>
static auto capture(Writer writer, Fault fault, int width,
                    std::ios_base::fmtflags alignment, bool exceptions) {
    Sink sink(fault);
    std::ostream out(&sink);
    static const std::locale locale(std::locale::classic(), new Grouping);
    out.imbue(locale);
    out << std::hex << std::showbase << std::setw(width) << std::setfill('*');
    out.setf(alignment, std::ios::adjustfield);
    const auto flags = out.flags();
    if (fault == prefailed) {
        out.setstate(std::ios::failbit);
    } else if (exceptions) {
        out.exceptions(std::ios::badbit | std::ios::failbit);
    }

    int status;
    try {
        status = writer(out);
    } catch (const std::ios_base::failure&) {
        status = 2;
    } catch (const std::runtime_error&) {
        status = 3;
    }

    check(out.getloc() == locale && out.flags() == flags && out.fill() == '*',
          "stream state");
    if (fault == ok) {
        check(status == 1 && sink.flushes == 1 && out.width() == 0,
              "flush");
        check(!sink.bytes.empty() && sink.bytes.back() == '\n'
                  && std::count(sink.bytes.begin(), sink.bytes.end(), '\n')
                         == 1,
              "line ending");
    } else {
        check(status != 1 && out.fail(), "failure hidden");
    }
    return std::make_tuple(sink.bytes, sink.flushes, status, out.rdstate(),
                           out.width());
}

static void test_bytes() {
    Sink sink;
    std::ostream out(&sink);
    const std::string generation = "0123456789abcdef0123456789abcdef";

    check(drain1(out, 1, -2, 3, -4, 5, -6), "drain1 write");
    check(sink.bytes == "NDRAIN1 1 -2 3 -4 5 -6\n", "drain1 bytes");
    check(sink.flushes == 1, "drain1 flush");

    sink.bytes.clear();
    check(drain2(out, 1, -2, 3, -4, 5, -6, 7, generation),
          "drain2 write");
    check(sink.bytes == "NDRAIN2 1 -2 3 -4 5 -6 7 " + generation + "\n",
          "drain2 bytes");
    check(sink.flushes == 2, "drain2 flush");
}

static void test_output() {
    using Fields = std::array<std::int64_t, 6>;
    const std::int64_t i64min = std::numeric_limits<std::int64_t>::min();
    const std::int64_t i64max = std::numeric_limits<std::int64_t>::max();
    const Fields base{1234567890123LL, -987654321LL, 42LL, -7LL,
                      1000000000LL, 1234567890123456LL};
    std::vector<Fields> fields;
    fields.push_back(base);
    fields.push_back({i64min, i64min, i64min, i64min, i64min, i64min});
    fields.push_back({i64max, i64max, i64max, i64max, i64max, i64max});
    fields.push_back({0, 0, 0, 0, 0, 0});
    fields.push_back({-1, -1, -1, -1, -1, -1});
    fields.push_back({i64min, i64max, i64min, i64max, i64min, i64max});
    fields.push_back({i64max, i64min, i64max, i64min, i64max, i64min});
    for (std::size_t index = 0; index < base.size(); ++index) {
        Fields low = base;
        low[index] = i64min;
        fields.push_back(low);
        Fields high = base;
        high[index] = i64max;
        fields.push_back(high);
    }

    const std::array<std::uint64_t, 4> completed_values{
        0, 1, 1234567890123ULL,
        std::numeric_limits<std::uint64_t>::max()};
    const std::array<std::string, 2> generations{
        "0123456789abcdef0123456789abcdef",
        "fedcba9876543210fedcba9876543210"};
    const std::array<int, 4> widths{0, 8, 64, 200};
    const std::array<std::ios_base::fmtflags, 3> aligns{
        std::ios::left, std::ios::right, std::ios::internal};
    const std::array<Fault, 6> faults{
        ok, short_write, missing_lf, failed_sync, thrown, prefailed};
    int cases1 = 0;
    int cases2 = 0;

    for (const Fields& f : fields) {
        for (int width : widths) {
            for (auto align : aligns) {
                for (Fault fault : faults) {
                    for (bool exceptions : {false, true}) {
                        if (exceptions && fault == prefailed) continue;
                        auto ref = [&](std::ostream& out) {
                            return reference1(out, f[0], f[1], f[2],
                                              f[3], f[4], f[5]);
                        };
                        auto fast = [&](std::ostream& out) {
                            return drain1(out, f[0], f[1], f[2],
                                          f[3], f[4], f[5]);
                        };
                        check(capture(ref, fault, width, align, exceptions)
                                  == capture(fast, fault, width, align,
                                             exceptions),
                              "different drain1 output");
                        ++cases1;
                    }
                }
            }
        }
        for (std::uint64_t completed : completed_values) {
            for (const std::string& generation : generations) {
                for (int width : widths) {
                    for (auto align : aligns) {
                        for (Fault fault : faults) {
                            for (bool exceptions : {false, true}) {
                                if (exceptions && fault == prefailed) continue;
                                auto ref = [&](std::ostream& out) {
                                    return reference2(
                                        out, f[0], f[1], f[2], f[3],
                                        f[4], f[5], completed, generation);
                                };
                                auto fast = [&](std::ostream& out) {
                                    return drain2(
                                        out, f[0], f[1], f[2], f[3],
                                        f[4], f[5], completed, generation);
                                };
                                check(capture(ref, fault, width, align,
                                              exceptions)
                                          == capture(fast, fault, width,
                                                     align, exceptions),
                                      "different drain2 output");
                                ++cases2;
                            }
                        }
                    }
                }
            }
        }
    }
    std::cout << "drain1_cases=" << cases1
              << " drain2_cases=" << cases2 << '\n';
}

static std::int64_t cpu_ns() {
    timespec t{};
    check(clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t) == 0, "clock");
    return t.tv_sec * 1000000000LL + t.tv_nsec;
}

template <class Writer>
static double measure(Writer writer, Sink& sink, std::ostream& out,
                      const std::string& expected, int loops) {
    sink.bytes.clear();
    const int control_flush = sink.flushes;
    check(writer(out), "benchmark write");
    check(sink.bytes == expected && sink.flushes == control_flush + 1,
          "benchmark bytes");

    sink.bytes.clear();
    const int timed_flush = sink.flushes;
    const auto start = cpu_ns();
    for (int i = 0; i < loops; ++i) {
        sink.bytes.clear();
        check(writer(out), "benchmark write");
    }
    const auto elapsed = cpu_ns() - start;
    check(sink.bytes == expected && sink.flushes == timed_flush + loops,
          "benchmark bytes and flush");
    return double(elapsed) / loops;
}

static void benchmark() {
    using Fields = std::array<std::int64_t, 6>;
    const Fields f{1234567890123LL, 4567890123LL, 987654321LL, 123456789LL,
                   1000000000LL, 1234567890123456LL};
    const std::uint64_t completed = 9876543210987ULL;
    const std::string generation = "0123456789abcdef0123456789abcdef";
    const std::string expected1 = line1(f[0], f[1], f[2], f[3], f[4], f[5])
        + "\n";
    const std::string expected2 =
        line2(f[0], f[1], f[2], f[3], f[4], f[5], completed, generation)
        + "\n";

    Sink sink;
    std::ostream out(&sink);
    auto ref1 = [&](std::ostream& stream) {
        return reference1(stream, f[0], f[1], f[2], f[3], f[4], f[5]);
    };
    auto fast1 = [&](std::ostream& stream) {
        return drain1(stream, f[0], f[1], f[2], f[3], f[4], f[5]);
    };
    auto ref2 = [&](std::ostream& stream) {
        return reference2(stream, f[0], f[1], f[2], f[3], f[4], f[5],
                          completed, generation);
    };
    auto fast2 = [&](std::ostream& stream) {
        return drain2(stream, f[0], f[1], f[2], f[3], f[4], f[5],
                      completed, generation);
    };

    std::cout << "round,order,drain1_ref_ns,drain1_fast_ns,"
                 "drain2_ref_ns,drain2_fast_ns\n";
    std::cout << std::fixed << std::setprecision(2);
    constexpr int kRounds = 9;
    constexpr int kLoops = 50000;
    for (int round = 0; round < kRounds; ++round) {
        const bool reverse = (round % 2 == 0);
        const char* order = reverse ? "BA" : "AB";
        double d1_ref, d1_fast, d2_ref, d2_fast;
        if (reverse) {
            d1_fast = measure(fast1, sink, out, expected1, kLoops);
            d1_ref = measure(ref1, sink, out, expected1, kLoops);
            d2_fast = measure(fast2, sink, out, expected2, kLoops);
            d2_ref = measure(ref2, sink, out, expected2, kLoops);
        } else {
            d1_ref = measure(ref1, sink, out, expected1, kLoops);
            d1_fast = measure(fast1, sink, out, expected1, kLoops);
            d2_ref = measure(ref2, sink, out, expected2, kLoops);
            d2_fast = measure(fast2, sink, out, expected2, kLoops);
        }
        if (round) {
            std::cout << round << ',' << order
                      << ',' << d1_ref << ',' << d1_fast
                      << ',' << d2_ref << ',' << d2_fast << '\n';
        }
    }
}

int main(int argc, char** argv) {
    if (argc == 1) {
        test_bytes();
        test_output();
        return 0;
    }
    check(argc == 2 && std::string_view(argv[1]) == "--bench",
          "use --bench");
    benchmark();
    return 0;
}
