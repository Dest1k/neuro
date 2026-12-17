// SPDX-License-Identifier: MIT
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace neuro::bt23 {
constexpr int N = 5120, K = 4096, R = 128;
static_assert(N * R + K * 2 == 663552 && N * K == 20971520);
struct alignas(4) Four { std::int8_t x, y, z, w; };
struct alignas(8) Select { std::uint32_t plus, minus; };
static_assert(sizeof(Four) == 4 && sizeof(Select) == 8);

#ifdef __CUDACC__
#define BT23_HD __host__ __device__ __forceinline__
#else
#define BT23_HD inline
#endif

// Four adjacent N8 fragments of one MMA lane. Never subtract whole words.
// Host validation guarantees that each signed difference fits in [-63,63].
BT23_HD std::uint32_t delta(std::int8_t pos, std::int8_t neg) {
    const auto signed_byte = std::int8_t(int(pos) - int(neg));
    return std::uint32_t(std::uint8_t(signed_byte));
}
BT23_HD void fragment(const Four* basis, int sub, Select sel, int word, std::uint32_t (&b)[4][2]) {
    #pragma unroll
    for (int t = 0; t < 4; ++t) {
        const auto plus = (sel.plus >> (8 * t)) & 127u;
        const auto minus = (sel.minus >> (8 * t)) & 127u;
        const Four p = basis[plus * 8 + sub], q = basis[minus * 8 + sub];
        b[0][word] |= delta(p.x, q.x) << (8 * t);
        b[1][word] |= delta(p.y, q.y) << (8 * t);
        b[2][word] |= delta(p.z, q.z) << (8 * t);
        b[3][word] |= delta(p.w, q.w) << (8 * t);
    }
}
#undef BT23_HD

using Bytes = std::vector<std::int8_t>;
Bytes load(const std::string& path, int length) {
    std::ifstream src(path, std::ios::binary);
    Bytes data(length);
    if (!src.read(reinterpret_cast<char*>(data.data()), length) || src.peek() != EOF || src.bad())
        throw std::runtime_error("unreadable or wrong length: " + path);
    return data;
}

struct Inputs {
    std::vector<Four> basis;
    std::vector<Select> sel;
    explicit Inputs(const Bytes& data) : basis(N * R / 4), sel(K / 4) {
        if (data.size() != N * R + K * 2) throw std::runtime_error("wrong compact length");
        // Physical column p=(part*32 + j*8 + sub) carries logical bt_row(p).
        // One 32-bit read gives a signed byte for each of four j values.
        for (int part = 0; part < N / 32; ++part) {
            for (int r = 0; r < R; ++r) {
                for (int sub = 0; sub < 8; ++sub) {
                    auto read = [&](int j) {
                        auto v = data[compact::bt_row(part * 32 + j * 8 + sub) * R + r];
                        if (v < -16 || v > 47) throw std::runtime_error("invalid signed basis");
                        return v;
                    };
                    basis[(part * R + r) * 8 + sub] = {read(0), read(1), read(2), read(3)};
                }
            }
        }
        for (int k = 0; k < K; ++k) {
            const int a = data[N * R + 2 * k], b = data[N * R + 2 * k + 1];
            if (a < 0 || a >= R || b < 0 || b >= R || a == b)
                throw std::runtime_error("invalid basis selector");
            sel[k >> 2].plus |= std::uint32_t(a) << ((k & 3) * 8);
            sel[k >> 2].minus |= std::uint32_t(b) << ((k & 3) * 8);
        }
    }

    // Exercise the same physical lane order and per-byte reconstruction on CPU.
    // Independent dense bytes come from the donor, not this decoder.
    void check_layout(const Bytes& raw) const {
        if (raw.size() != N * K) throw std::runtime_error("wrong raw length");
        Bytes actual(N * K, -128);
        for (int n = 0; n < N; n += 128) {
            for (int wn = 0; wn < 128; wn += 64) {
                for (int lane = 0; lane < 32; ++lane) {
                    const int sub = lane >> 2;
                    for (int k = 0; k < K; k += 32) {
                        for (int p = 0; p < 2; ++p) {
                            const int col = n + wn + p * 32;
                            std::uint32_t b[4][2]{};
                            for (int w = 0; w < 2; ++w) {
                                const int base = k + (lane & 3) * 4 + w * 16;
                                fragment(basis.data() + col * R / 4, sub, sel[base / 4], w, b);
                                for (int j = 0; j < 4; ++j) {
                                    const int offset = compact::bt_row(col + j * 8 + sub) * K + base;
                                    for (int t = 0; t < 4; ++t) {
                                        const int v = (b[j][w] >> (8 * t)) & 255;
                                        if (actual[offset + t] != -128) throw std::runtime_error("lane overlap");
                                        actual[offset + t] = std::int8_t(v < 128 ? v : v - 256);
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        for (int i = 0; i < N * K; ++i)
            if (actual[i] == -128 || actual[i] != raw[i])
                throw std::runtime_error("CPU mismatch at signed Bt byte " + std::to_string(i));
    }
};
} // namespace neuro::bt23
