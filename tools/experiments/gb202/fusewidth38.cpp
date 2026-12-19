// SPDX-License-Identifier: MIT
// Host-only enumeration of the packed A writes. No CUDA runtime calls.
#include "compact_layout.cuh"
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
constexpr int rows = 1536;
constexpr int inner = 4096;
constexpr int words = inner / 4;
constexpr int row_step_bytes = 8 * 64;
constexpr int threads = 256;

void check(bool ok) {
    if (!ok) throw std::runtime_error("invalid packed A coverage");
}

std::vector<int> enumerate(int stripes) {
    std::vector<int> output(rows * words, -1);
    // Each entry records the logical word assigned to that physical address.
    for (int row = 0; row < rows; row += 4) {
        for (int x = 0; x < stripes; ++x) {
            for (int tid = 0; tid < threads; ++tid) {
                for (int step = 0; step < 4 / stripes; ++step) {
                    const int col = x * (words / stripes) + tid + step * threads;
                    check(col >= 0 && col < words);
                    const int first = neuro::compact::offset(neuro::compact::a_row(row), col * 4);
                    for (int lane = 0; lane < 4; ++lane) {
                        const int pos = first + lane * row_step_bytes;
                        check(pos >= 0 && pos <= rows * inner - 4 && pos % 4 == 0);
                        check(output[pos / 4] == -1);
                        output[pos / 4] = (row + lane) * words + col;
                    }
                }
            }
        }
    }
    // Independent inverse mapping from the physical K64 slab and row.
    for (int pos = 0; pos < rows * inner; pos += 4) {
        const int slab = pos / 8192;
        const int p = (slab / 64) * 128 + (pos / 64) % 128;
        const int row = p / 64 * 64 + p % 8 * 8 + p / 8 % 8;
        const int k = slab % 64 * 64 + ((pos / 16 % 4) ^ (p / 2 % 4)) * 16 + pos % 16;
        check(output[pos / 4] == row * words + k / 4);
    }
    check(output.back() == (rows - 1) * words + 4044 / 4);
    std::cout << "stripes=" << stripes << " blocks=" << stripes * (rows / 4)
              << " words=" << output.size() << " last_row=" << output.back() / words
              << " last_k=" << (output.back() % words) * 4 << '\n';
    return output;
}
} // namespace

int main() {
    const auto control = enumerate(4);
    check(control == enumerate(2));
    std::cout << "PASS identical packed layout\n";
}
