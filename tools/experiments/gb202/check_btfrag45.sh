#!/bin/sh
# Check the actual unrolled loop's register routing on the host. A tag is
# (ldmatrix argument, register ordinal), not a simulation of a warp or MMA.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
lane=../../../native/cuda/fullk_lane.cuh
sed -n '/^    const int wm = /,/^    const int bo = /p' "$lane" >"$tmp/offsets.inc"
sed -n '/^            for (int first = /,/^            }$/p' "$lane" >"$tmp/loop.inc"
grep -q NEURO_BTFRAG45 "$tmp/loop.inc"
grep -q NEURO_AFRAG46 "$tmp/loop.inc"
cat >"$tmp/check.cpp" <<'CPP'
#include <cassert>
#include <cstdint>
#include <cstdio>

int main() {
    [[maybe_unused]] constexpr int Rows = 128, Cols = 128, Group = 1, Stripe = 2;
    [[maybe_unused]] constexpr bool Packed = true, Transcript = true;
    unsigned calls = 0;
    for (int tid = 0; tid < 128; ++tid) {
        const int lane = tid & 31, warp = tid >> 5;
#include "offsets.inc"
        std::uint32_t d[32][4]{};
        for (int m = 0; m < 32; ++m) {
            for (int half = 0; half < 2; ++half) {
                const unsigned cur = half * (Rows + Cols) * 64;
                unsigned loads = 0, ops = 0;
                const auto ldmatrix_x4 = [&](std::uint32_t (&out)[4], unsigned address) {
                    ++loads;
                    for (int x = 0; x < 4; ++x) out[x] = address + 4 * x;
                };
                const auto mma_16832 = [&](auto& dest, const auto& a, const auto& b) {
                    const unsigned k = (ops / 32) * 32;
#ifdef NEURO_AFRAG46
                    const unsigned i = (ops % 32) / 8, j = ops % 8;
#else
                    const unsigned i = ops % 4, j = (ops % 32) / 4;
#endif
                    assert(&dest == &d[8 * i + j]);
                    assert(dest[0] == 4 * unsigned(m) + 2 * unsigned(half) + ops / 32);
                    for (int x = 0; x < 4; ++x)
                        assert(a[x] == cur + (ao ^ k) + i * 1024 + 4 * x);
                    for (int x = 0; x < 2; ++x)
                        assert(b[x] == cur + (bo ^ k) + (j / 2) * 1024 + (j % 2) * 8 + 4 * x);
                    ++dest[0];
                    ++ops;
                    ++calls;
                };
#include "loop.inc"
                assert(loads == 16 && ops == 64);
            }
        }
        for (const auto& acc : d) assert(acc[0] == 128);
    }
    std::printf("verified %u MMA operand selections\n", calls);
}
CPP
for flag in '' '-DNEURO_BTFRAG45=1' '-DNEURO_AFRAG46=1'; do
    printf '%s ' "${flag:-control}"
    "${CXX:-c++}" -std=c++17 -Wall -Wextra -Werror -Wno-unknown-pragmas $flag \
        "$tmp/check.cpp" -o "$tmp/check"
    "$tmp/check"
done
