// SPDX-License-Identifier: MIT
// Compare host preparation on a compact device miss, including the next job.
#include "neuro/pearl_input.hpp"
#include "compact_layout.cuh"
#include <chrono>
#include <cstring>
#include <iostream>

namespace neuro {
namespace original {
#include "upload.inc"
}
namespace borrowed {
#define NEURO_BTVIEW41 1
#include "upload.inc"
#undef NEURO_BTVIEW41
}

using Bytes = std::vector<std::int8_t>;
using Clock = std::chrono::steady_clock;
using Ns = std::chrono::nanoseconds;
constexpr int rows = 5120;
constexpr std::size_t count = rows * fullk::inner;

struct Sample { Ns upload, replace; };

pearl::PreparedInput prepare(int job) {
    pearl::Request r;
    r.shape = {1536, rows};
    r.header.assign(pearl::header_bytes, 0x33);
    r.header[0] = static_cast<std::uint8_t>(job);
    r.seed.assign(pearl::attempt_seed_bytes, 0x5a);
    r.defer_a_noise = r.narrow_deferred = true;
    return pearl::prepare_zero_b(r, [] {});
}

template<class Uploads, class Prepare>
Sample run(Prepare upload, const Bytes& expected) {
    const auto input = prepare(1);
    if (!input.noisy.bt.empty() || !input.noisy.bt_resident_stamp)
        throw std::runtime_error("expected a cached input");
    Ns elapsed{};
    {
        Uploads u;
        const auto start = Clock::now();
        auto* p = upload(u, input.noisy, true, count);
        elapsed = std::chrono::duration_cast<Ns>(Clock::now() - start);
        if (p != u.bt_fallback.data() || u.bt_fallback != expected)
            throw std::runtime_error("wrong packed upload");
    }
    const auto start = Clock::now();
    const auto next = prepare(2);
    const auto replace = std::chrono::duration_cast<Ns>(Clock::now() - start);
    if (next.noisy.bt_resident_stamp == input.noisy.bt_resident_stamp)
        throw std::runtime_error("job did not replace Bt");
    return {elapsed, replace};
}

void compare(bool balanced, bool view_only) {
    auto input = prepare(1);
    Bytes data;
    pearl::copy_cached_noisy_bt(input.noisy.bt_resident_stamp, data);
    original::Uploads ref;
    original::pack_compact_bt(ref, data.data(), rows);
    borrowed::Uploads dense, external;
    auto* p = borrowed::prepare_bt_upload(dense, input.noisy, false, count);
    if (p != dense.bt_fallback.data() || dense.bt_fallback != data)
        throw std::runtime_error("dense upload changed");
    input.noisy.bt = std::move(data);
    input.noisy.bt_resident_stamp = 0;
    p = borrowed::prepare_bt_upload(external, input.noisy, true, count);
    if (p != external.bt_fallback.data() || external.bt_fallback != ref.bt_fallback)
        throw std::runtime_error("external upload changed");
    prepare(2);
    const auto a = [&] { return run<original::Uploads>(original::prepare_bt_upload, ref.bt_fallback); };
    const auto b = [&] { return run<borrowed::Uploads>(borrowed::prepare_bt_upload, ref.bt_fallback); };
    if (view_only) {
        // Keep the copy path out of the allocation history between samples.
        std::cout << "sample,view_pack_ns,after_view_ns\n";
        for (int i = -4; i < 32; ++i) {
            const auto v = b();
            if (i >= 0)
                std::cout << i << ',' << v.upload.count() << ',' << v.replace.count() << '\n';
        }
        return;
    }
    std::cout << "pair,order,copy_pack_ns,view_pack_ns,after_copy_ns,after_view_ns\n";
    for (int i = -4; i < 32; ++i) {
        const int phase = (i + 4) % 4;
        const bool reversed = balanced ? (phase == 1 || phase == 2) : phase % 2 != 0;
        const auto first = reversed ? b() : a();
        const auto second = reversed ? a() : b();
        const auto& left = reversed ? second : first;
        const auto& right = reversed ? first : second;
        if (i >= 0)
            std::cout << i << ',' << (reversed ? "BA" : "AB") << ',' << left.upload.count()
                      << ',' << right.upload.count() << ',' << left.replace.count()
                      << ',' << right.replace.count() << '\n';
    }
}
} // namespace neuro

int main(int argc, char** argv) {
    const bool balanced = argc == 2 && std::strcmp(argv[1], "--balanced") == 0;
    const bool view_only = argc == 2 && std::strcmp(argv[1], "--view-only") == 0;
    if (argc != 1 && !balanced && !view_only) return 2;
    neuro::compare(balanced, view_only);
}
