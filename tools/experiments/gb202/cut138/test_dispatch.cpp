// SPDX-License-Identifier: MIT
// CPU only. Check the submission boundaries without launching an executor.
#include "interrupt.hpp"

#include <cstdlib>
#include <initializer_list>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
constexpr unsigned widths[] = {2, 4, 8, 16};
constexpr unsigned limit = 64;

void check(bool ok, const char* message) {
    if (!ok) throw std::logic_error(message);
}

void reject(unsigned width, unsigned prefix) {
    bool called = false;
    try {
        cut138::dispatch(width, prefix, [&](unsigned, unsigned count, unsigned) {
            called = true;
            return count;
        });
    } catch (const std::invalid_argument&) {
        check(!called, "invalid input reached submit");
        return;
    }
    throw std::logic_error("accepted invalid width or prefix");
}

struct Interrupted {};
enum class Fault { none, short_count, excess_count, exception };

void exercise(unsigned width, unsigned prefix, unsigned at, Fault fault) {
    unsigned next = 0;
    bool injected = false;
    auto submit = [&](unsigned base, unsigned count, unsigned stop_after) {
        check(!injected, "dispatch continued after failure");
        check(base == next && base < limit, "skipped or repeated position");
        check(count == (base == 16 ? width : 2), "unexpected batch width");
        check(stop_after == (base == 16 ? prefix : 0), "wrong interruption point");
        // All reservations are consumed, including the cancelled suffix.
        next += count;
        const unsigned done = stop_after ? stop_after : count;
        if (base != at) return done;
        injected = true;
        if (fault == Fault::exception) throw Interrupted{};
        if (fault == Fault::short_count) return done - 1;
        return done + 1;
    };
    try {
        const auto completed = cut138::dispatch(width, prefix, submit);
        check(fault == Fault::none && next == limit, "expected failure or incomplete coverage");
        check(completed == limit - width + prefix, "incorrect completion count");
    } catch (const Interrupted&) {
        check(injected && fault == Fault::exception, "unexpected interruption");
    } catch (const std::runtime_error&) {
        check(injected && (fault == Fault::short_count || fault == Fault::excess_count),
              "unexpected count failure or replaced callback exception");
    }
}
}  // namespace

int main() try {
    const unsigned maximum = std::numeric_limits<unsigned>::max();
    for (unsigned width : {0u, 1u, 3u, 6u, 12u, 17u, 32u, 64u, maximum})
        reject(width, 1);
    unsigned cases = 0;
    for (unsigned width : widths) {
        for (unsigned prefix : {0u, width, width + 1, maximum})
            reject(width, prefix);
        for (unsigned prefix = 1; prefix < width; ++prefix) {
            exercise(width, prefix, limit, Fault::none);
            ++cases;
            // Inject at every callback, including the cut and first recovery pair.
            for (unsigned base = 0; base < limit; base += 2) {
                if (base > 16 && base < 16 + width) continue;
                for (auto fault : {Fault::short_count, Fault::excess_count, Fault::exception})
                    exercise(width, prefix, base, fault);
            }
        }
    }
    check(cases == 26, "missing prefix combinations");
    std::cout << "CUT138 CPU OK: 26 width/prefix pairs, every callback failure checked\n";
    return EXIT_SUCCESS;
} catch (const std::exception& e) {
    std::cerr << "CUT138: " << e.what() << '\n';
    return EXIT_FAILURE;
}
