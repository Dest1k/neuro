// SPDX-License-Identifier: MIT
// One binary: H uses the HOSTMARKS47 fixture; C disables only timing at runtime.
#define main hostmarks47_main
#include "../hostmarks47/check.cpp"
#undef main

int main(int argc, char** argv) try {
    require(argc == 2);
    const std::string mode(argv[1]);
    if (mode == "H") return hostmarks47_main(argc, argv);
    require(mode == "C");
    constexpr std::uint64_t total_attempts = 384;
    AttemptProfile profile;
    profile.sample = true;
    std::uint64_t rollovers = 0;
    std::uint64_t digest = 14695981039346656037ULL;
    for (std::uint64_t attempt = 0; attempt < total_attempts; ++attempt) {
        if (attempt % 64 == 0) ++rollovers;
        std::istringstream frame(std::to_string(attempt));
        std::uint64_t sequence = 0;
        frame >> sequence;
        require(frame && sequence == attempt);
        digest ^= sequence;
        digest *= 1099511628211ULL;
        observed = {};
        dispatch(profile, false);
        require(observed.calls == 1 && !observed.sampled && !observed.issue);
    }
    require(rollovers == 6);
    std::cout << "COST55 C attempts=" << total_attempts << " rollovers=" << rollovers
              << " digest=" << digest << '\n';
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
