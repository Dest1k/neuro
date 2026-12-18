// SPDX-License-Identifier: MIT
#include "blake3.h"

#include <array>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
constexpr int inner = 4096;
constexpr std::uint64_t mask = ~std::uint64_t{0};
constexpr char domain[] = "neuro/zero-b/row-seed/v1";

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

std::uint64_t splitmix64(std::uint64_t value) {
    value = (value + 0x9E3779B97F4A7C15ull) & mask;
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9ull) & mask;
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EBull) & mask;
    return value ^ (value >> 31);
}

std::uint64_t fold_seed(const std::array<std::uint8_t, 32>& seed) {
    std::uint64_t result = 0;
    for (std::size_t i = 0; i < seed.size(); ++i) result ^= std::uint64_t(seed[i]) << ((i % 8) * 8);
    return result;
}

std::array<std::uint8_t, 32> digest(const std::uint8_t* data, std::size_t size,
                                    const std::array<std::uint8_t, 32>* key = nullptr) {
    blake3_hasher hasher;
    if (key) blake3_hasher_init_keyed(&hasher, key->data());
    else blake3_hasher_init(&hasher);
    blake3_hasher_update(&hasher, data, size);
    std::array<std::uint8_t, 32> output{};
    blake3_hasher_finalize(&hasher, output.data(), output.size());
    return output;
}

std::array<std::uint8_t, 32> root_seed(unsigned index) {
    std::array<std::uint8_t, 32> root{};
    for (std::size_t i = 0; i < root.size(); ++i) root[i] = static_cast<std::uint8_t>((i * i * 13 + i * 17 + 29) & 255);
    require(index < 64, "attempt index outside 0..63");
    if (index == 0) return root;
    std::vector<std::uint8_t> message(domain, domain + sizeof(domain) - 1);
    message.insert(message.end(), root.begin(), root.end());
    for (unsigned b = 0; b < 4; ++b) message.push_back(static_cast<std::uint8_t>(index >> (8 * b)));
    return digest(message.data(), message.size());
}

std::vector<std::uint8_t> hex(std::string_view text) {
    require(text.size() % 2 == 0, "odd hex length");
    auto digit = [](char c) -> unsigned {
        if (c >= '0' && c <= '9') return static_cast<unsigned>(c - '0');
        if (c >= 'a' && c <= 'f') return static_cast<unsigned>(c - 'a' + 10);
        if (c >= 'A' && c <= 'F') return static_cast<unsigned>(c - 'A' + 10);
        throw std::runtime_error("invalid hex");
    };
    std::vector<std::uint8_t> out(text.size() / 2);
    for (std::size_t i = 0; i < out.size(); ++i) out[i] = static_cast<std::uint8_t>(digit(text[i * 2]) * 16 + digit(text[i * 2 + 1]));
    return out;
}

std::string hex(const std::uint8_t* data, std::size_t size) {
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (std::size_t i = 0; i < size; ++i) out << std::setw(2) << unsigned(data[i]);
    return out.str();
}

std::array<std::uint8_t, 52> config() {
    std::array<std::uint8_t, 52> out{};
    // Protocol fields are little-endian irrespective of host byte order.
    static_assert(inner == 4096);
    out[1] = 16;
    out[4] = 128;
    out[9] = 7;
    out[15] = 15;
    return out;
}

std::array<std::uint8_t, 32> zero_root(std::size_t bytes, const std::array<std::uint8_t, 32>& key) {
    blake3_hasher hasher;
    blake3_hasher_init_keyed(&hasher, key.data());
    std::array<std::uint8_t, 65536> zeros{};
    require(bytes % zeros.size() == 0, "zero matrix is not chunk aligned");
    for (std::size_t left = bytes; left; left -= zeros.size()) blake3_hasher_update(&hasher, zeros.data(), zeros.size());
    std::array<std::uint8_t, 32> output{};
    blake3_hasher_finalize(&hasher, output.data(), output.size());
    return output;
}

int number(const std::string& value, int low, int high) {
    std::size_t used = 0;
    const int result = std::stoi(value, &used);
    require(used == value.size() && result >= low && result <= high, "invalid numeric argument");
    return result;
}

} // namespace

int main(int argc, char** argv) {
    try {
        require(argc == 9, "usage: geo1_recovery_oracle --index N --rows R --cols C --header-hex HEX");
        int index = -1, rows = 0, cols = 0;
        std::string header_hex;
        for (int i = 1; i < argc; i += 2) {
            const std::string flag = argv[i], value = argv[i + 1];
            if (flag == "--index") index = number(value, 0, 63);
            else if (flag == "--rows") rows = number(value, 128, 16384);
            else if (flag == "--cols") cols = number(value, 128, 16384);
            else if (flag == "--header-hex") header_hex = value;
            else throw std::runtime_error("unknown argument");
        }
        require(index >= 0 && rows > 0 && cols > 0 && rows % 128 == 0 && cols % 128 == 0, "invalid attempt or geometry");
        const auto header = hex(header_hex);
        require(header.size() == 76, "header must contain 76 bytes");
        const auto cfg = config();
        std::vector<std::uint8_t> key_input(header.begin(), header.end());
        key_input.insert(key_input.end(), cfg.begin(), cfg.end());
        const auto key = digest(key_input.data(), key_input.size());

        std::vector<std::uint8_t> signal(static_cast<std::size_t>(rows) * inner, 0);
        for (int attempt = 0; attempt <= index; ++attempt) {
            const auto seed = root_seed(attempt);
            const auto folded = fold_seed(seed);
            const auto row = splitmix64(folded ^ 0xD1B54A32D192ED03ull) % rows;
            for (int k = 0; k < inner; ++k) {
                const auto position = row * inner + k;
                const auto word = splitmix64(folded ^ ((position * 0x9E3779B97F4A7C15ull) & mask));
                signal[position] = static_cast<std::uint8_t>(((word >> 32) % 128) - 64);
            }
        }
        const auto commitment_a = digest(signal.data(), signal.size(), &key);
        const auto commitment_b = zero_root(static_cast<std::size_t>(cols) * inner, key);
        std::cout << "{\"commitment_a\":\"" << hex(commitment_a.data(), commitment_a.size())
                  << "\",\"commitment_b\":\"" << hex(commitment_b.data(), commitment_b.size())
                  << "\",\"attempt_index\":" << index << ",\"rows\":" << rows << ",\"cols\":" << cols << "}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_recovery_oracle: " << error.what() << '\n';
        return 1;
    }
}
