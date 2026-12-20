// SPDX-License-Identifier: MIT
// C++17 only. Fixed boundary cases use no CUDA headers or layout helpers.
#include "roworacle93.hpp"
#include <algorithm>
#include <iostream>

int main() {
    using Bytes = std::vector<std::int8_t>;
    Bytes signal(64 * 4096), uniform(1536 * 128), pairs(2 * 4096), noisy(1536 * 4096);
    std::array<std::uint8_t, 1536> slots{};
    slots[0] = 1;
    slots[1535] = 64;
    int attempt = 63;
    for (int c = 0; c < 4096; ++c) pairs[2 * c + 1] = 127;
    const auto check = [&] { check_packed93(signal, uniform, pairs, noisy, slots, attempt); };
    int rejected = 0;
    const auto reject = [&](const std::string& reason) {
        try {
            check();
        } catch (const std::runtime_error& e) {
            if (std::string(e.what()).find(reason) == std::string::npos) throw;
            ++rejected;
            return;
        }
        throw std::runtime_error("expected rejection for " + reason);
    };

    // A bad pair still produces the right arithmetic result on zero inputs.
    check();
    pairs.back() = 0;
    reject("equal indices at column 4095");
    pairs.back() = -1;
    reject("negative index 255 at column 4095");
    pairs.back() = 127;
    pairs[0] = -128;
    reject("positive index 128 at column 0");
    pairs[0] = 0;
    for (const int bad : {-17, 48}) {
        uniform.back() = static_cast<std::int8_t>(bad);
        reject("invalid uniform at row 1535, index 127");
    }
    uniform.back() = 0;
    const auto bad_size = [&](Bytes& v, const char* name) {
        v.push_back(0);
        reject(name);
        v.pop_back();
        const auto last = v.back();
        v.pop_back();
        reject(name);
        v.push_back(last);
    };
    bad_size(signal, "signal has");
    bad_size(uniform, "uniform has");
    bad_size(pairs, "pairs has");
    bad_size(noisy, "noisy has");
    for (const int bad : {0, 64}) {
        attempt = bad;
        reject("outside 1..63");
    }
    attempt = 63;
    slots[2] = 65;
    reject("exceeds current attempt");
    slots[2] = 1;
    reject("duplicate nonzero slot");
    slots[2] = 0;
    slots[1535] = 63;
    reject("no entry for the current");
    slots[1535] = 64;

    // For all but three positions the two nonzero signal rows cancel the
    // uniform differences. Input endpoints force both directions of wrap.
    std::fill_n(signal.begin(), 4096, -63);
    std::fill_n(signal.end() - 4096, 4096, 63);
    uniform[0] = uniform.back() = 47;
    uniform[127] = uniform[1535 * 128] = -16;
    signal[0] = 127;
    noisy[0] = -66;  // 127 + 63
    signal[63 * 4096 + 4095] = -128;
    noisy[6291407] = 65;  // -128 - 63
    signal[63 * 4096 + 4047] = 127;
    noisy[6291455] = 64;
    check();
    noisy[6291455] ^= 1;
    noisy[6291407] ^= 1;
    reject("physical byte 6291407, physical row 1535, logical row 1535, column 4095, slot 64");
    noisy[6291407] ^= 1;
    reject("physical byte 6291455, physical row 1535, logical row 1535, column 4047, slot 64");
    std::cout << "independent oracle: two valid inputs, " << rejected << " rejections\n";
}
