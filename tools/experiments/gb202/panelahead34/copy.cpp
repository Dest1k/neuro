// Standalone CPU observation. No miner, CUDA or external dependencies.
#include <chrono>
#include <cstddef>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
constexpr std::size_t row_bytes = 4096;
constexpr std::size_t panel_bytes = 1536 * row_bytes;
constexpr int copies = 64;
constexpr int pairs = 36;
auto* volatile copy_bytes = &std::memcpy;

struct Buffers {
    std::vector<unsigned char> src, dst;
    explicit Buffers(std::size_t n) : src(n), dst(n, 0) {
        for (std::size_t i = 0; i < n; ++i)
            src[i] = static_cast<unsigned char>(i * 11 + 3);
    }

    long long measure() {
        using namespace std::chrono;
        const auto start = steady_clock::now();
        for (int j = 0; j < copies; ++j) {
            ++src[j];
            copy_bytes(dst.data(), src.data(), src.size());
            if (dst[j] != src[j])
                throw std::runtime_error("missing copy");
        }
        const auto stop = steady_clock::now();
        if (std::memcmp(src.data(), dst.data(), src.size()) != 0)
            throw std::runtime_error("copy mismatch");
        return duration_cast<nanoseconds>(stop - start).count();
    }
};
}  // namespace

int main() {
    Buffers panel(panel_bytes), row(row_bytes);
    std::cout << "pair,position,bytes,copies,total_ns\n";
    for (int pair = -4; pair < pairs; ++pair) {
        for (int position = 0; position < 2; ++position) {
            auto& target = ((pair + position) % 2 == 0) ? panel : row;
            const auto elapsed = target.measure();
            if (pair >= 0)
                std::cout << pair << ',' << position << ',' << target.src.size()
                          << ',' << copies << ',' << elapsed << '\n';
        }
    }
    return std::cout.flush() ? 0 : 1;
}
