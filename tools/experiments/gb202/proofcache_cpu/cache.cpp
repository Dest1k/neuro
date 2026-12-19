// SPDX-License-Identifier: MIT
#include "../../../../native/proof/pearl_proof.cpp"

#include <chrono>
#include <iostream>
#include <thread>

namespace {
using Digest = neuro::pearl::Digest;
using Clock = std::chrono::steady_clock;
constexpr std::size_t length = 5120 * 4096;

Digest key(unsigned value) {
    Digest result{};
    for (std::size_t i = 0; i < result.size(); ++i)
        result[i] = static_cast<std::uint8_t>(value + i * 17);
    return result;
}

Digest measure(const Digest& digest, std::vector<std::int64_t>& samples) {
    const auto start = Clock::now();
    const auto root = neuro::proof::zero_digest(length, digest);
    const auto end = Clock::now();
    if (root == Digest{}) throw std::runtime_error("empty zero root");
    samples.push_back(std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count());
    return root;
}

void print(const char* name, const std::vector<std::int64_t>& values) {
    std::cout << ",\"" << name << "\":[";
    const char* sep = "";
    for (auto v : values) {
        std::cout << sep << v;
        sep = ",";
    }
    std::cout << ']';
}
}

int main() {
    const auto a = key(3), b = key(97);
    std::vector<std::int64_t> cold_job, cold_thread, warm;
    const auto reference = neuro::proof::zero_digest(length, a);
    for (unsigned i = 0; i < 16; ++i) {
        const auto digest = key(i * 29 + 11);
        if (digest == a || digest == b) throw std::logic_error("duplicate key");
        const auto root = measure(digest, cold_job);
        if (root != measure(digest, warm)) throw std::runtime_error("changed root");
        measure(b, cold_job);
        if (neuro::proof::zero_digest(length, a) != reference)
            throw std::runtime_error("different restored root");
    }
    for (unsigned i = 0; i < 16; ++i) {
        Digest other{};
        std::thread worker([&] { other = measure(a, cold_thread); });
        worker.join();
        if (other != reference) throw std::runtime_error("different thread root");
    }
    while (warm.size() < 64)
        if (measure(a, warm) != reference) throw std::runtime_error("changed cached root");

    std::cout << "{\"schema\":\"neuro.proofcache_direct.v2\",\"length\":" << length;
    print("cold_job_ns", cold_job);
    print("cold_thread_ns", cold_thread);
    print("warm_ns", warm);
    std::cout << "}\n";
}
