// SPDX-License-Identifier: MIT
// Exercise the real exit protocol without calling CUDA or running a miner.
#include "exit_barrier.hpp"
#include <iostream>
#include <string>
int main(int argc, char** argv) {
    try {
        const int fd = bc_exit::channel();
        if (argc != 2) return 2;
        std::cout << "pinned" << std::endl;
        char start;
        if (!std::cin.get(start) || start != 'G') return 3;
        bc_exit::retire(fd, [&] {
            if (std::string(argv[1]) == "fail") throw std::runtime_error("reset failed");
        });
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
