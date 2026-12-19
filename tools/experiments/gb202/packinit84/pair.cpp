// SPDX-License-Identifier: MIT
// Compare the actual host functions with and without forced zero-initialization.
#include "neuro/pearl_input.hpp"
#include "compact_layout.cuh"
#include <chrono>
#include <cstring>
#include <iostream>
#include <memory>
#include <type_traits>
#include <utility>

namespace neuro {
#define NEURO_PACKINIT84 0
namespace original {
#include "upload.inc"
}
#define NEURO_BTVIEW41 1
namespace borrowed {
#include "upload.inc"
}
#undef NEURO_PACKINIT84
#define NEURO_PACKINIT84 1
namespace borrowed_fast {
#include "upload.inc"
}
#undef NEURO_BTVIEW41
namespace fast {
#include "upload.inc"
}
#undef NEURO_PACKINIT84

using Bytes = std::vector<std::int8_t>;
using Clock = std::chrono::steady_clock;
constexpr int rows = 5120;
constexpr int inner = fullk::inner;
static_assert(inner == 4096);

void check(bool ok) {
    if (!ok) throw std::runtime_error("PACKINIT84 invariant failed");
}

// Check address coverage, then reconstruct the bytes by inverting the layout
// from each destination ordinal, independently of compact::offset and bt_row.
Bytes reference(const Bytes& data) {
    const auto n = data.size() / inner;
    std::vector<bool> seen(data.size() / 16), row_seen(n);
    for (std::size_t p = 0; p < n; ++p) {
        const std::size_t r = compact::bt_row(p);
        check(r < n && !row_seen[r]);
        row_seen[r] = true;
        for (int k = 0; k < inner; k += 16) {
            const std::size_t dst = compact::offset(p, k);
            check(dst % 16 == 0 && dst / 16 < seen.size() && !seen[dst / 16]);
            seen[dst / 16] = true;
        }
    }
    Bytes expected(data.size());
    for (std::size_t v = 0; v < seen.size(); ++v) {
        check(seen[v]);
        const auto slab = v / 512;
        const auto p = (slab / 64) * 128 + (v / 4) % 128;
        const auto row = (p / 64) * 64 + ((p / 2) % 4) * 16 + ((p / 8) % 8) * 2 + p % 2;
        const auto k = (slab % 64) * 64 + ((v % 4) ^ ((p / 2) % 4)) * 16;
        std::memcpy(expected.data() + v * 16, data.data() + row * inner + k, 16);
    }
    return expected;
}

template<class U, class Prepare>
auto run(Prepare prepare, const fullk::Input& input, bool sparse, const Bytes& expected) {
    U u;
    const auto start = Clock::now();
    const auto* out = prepare(u, input, sparse, expected.size());
    const auto stop = Clock::now();
    if constexpr (std::is_same_v<U, fast::Uploads> || std::is_same_v<U, borrowed_fast::Uploads>) {
        if (sparse && input.shape.cols == rows)
            check(u.packed_bt && out == u.packed_bt.get() && u.bt_fallback.capacity() == 0);
        else
            check(!u.packed_bt && out == (input.bt.empty() || sparse ? u.bt_fallback.data() : input.bt.data()));
    }
    check(out && std::memcmp(out, expected.data(), expected.size()) == 0);
    return std::chrono::duration_cast<std::chrono::nanoseconds>(stop - start).count();
}

template<class A, class B>
void compare(const char* mode, const char* source, A a, B b) {
    for (int i = -4; i < 32; ++i) {
        const int phase = (i + 4) % 4;
        const bool reversed = phase == 1 || phase == 2;
        const auto first = reversed ? b() : a();
        const auto second = reversed ? a() : b();
        if (i >= 0)
            std::cout << mode << ',' << source << ',' << i << ',' << (reversed ? "BA" : "AB")
                      << ',' << (reversed ? second : first) << ',' << (reversed ? first : second) << '\n';
    }
}

void exercise(const char* mode) {
    fullk::Input ext{};
    ext.shape = {1536, 6016};
    ext.bt.resize(6016 * inner);
    std::uint32_t x = 1;
    for (auto& b : ext.bt) {
        x = x * 1664525u + 1013904223u;
        b = static_cast<std::int8_t>(x >> 24);
    }
    run<fast::Uploads>(fast::prepare_bt_upload, ext, true, reference(ext.bt));
    ext.shape.cols = rows;
    ext.bt.resize(rows * inner);
    run<fast::Uploads>(fast::prepare_bt_upload, ext, false, ext.bt);
    const auto expected = reference(ext.bt);
    compare(mode, "external",
            [&] { return run<original::Uploads>(original::prepare_bt_upload, ext, true, expected); },
            [&] { return run<fast::Uploads>(fast::prepare_bt_upload, ext, true, expected); });

    pearl::Request r;
    r.shape = ext.shape;
    r.header.assign(pearl::header_bytes, 0x33);
    r.seed.assign(pearl::attempt_seed_bytes, 0x5a);
    r.defer_a_noise = r.narrow_deferred = true;
    const auto cached = pearl::prepare_zero_b(r, [] {}).noisy;
    check(cached.bt.empty() && cached.bt_resident_stamp);
    Bytes data;
    pearl::copy_cached_noisy_bt(cached.bt_resident_stamp, data);
    check(data.size() == rows * inner);
    run<borrowed_fast::Uploads>(borrowed_fast::prepare_bt_upload, cached, false, data);
    const auto packed = reference(data);
    compare(mode, "copy",
            [&] { return run<original::Uploads>(original::prepare_bt_upload, cached, true, packed); },
            [&] { return run<fast::Uploads>(fast::prepare_bt_upload, cached, true, packed); });
    compare(mode, "view",
            [&] { return run<borrowed::Uploads>(borrowed::prepare_bt_upload, cached, true, packed); },
            [&] { return run<borrowed_fast::Uploads>(borrowed_fast::prepare_bt_upload, cached, true, packed); });
}
} // namespace neuro

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    neuro::exercise(argv[1]);
}
