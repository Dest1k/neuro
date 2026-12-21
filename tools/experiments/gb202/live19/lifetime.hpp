// SPDX-License-Identifier: MIT
#pragma once
#include "../bcexit7/exit_barrier.hpp"
#include <csignal>
#include <ctime>

namespace live19 {
// Worker-local last resort. The operator owns the earlier stop and independent
// service recovery. A process killed by the timer has no successful release.
inline int arm() {
    const int fd = bc_exit::channel();
    sockaddr_storage peer{};
    socklen_t len = sizeof(peer);
    pollfd channel{fd, POLLIN, 0};
    sigset_t mask{};
    struct sigaction action{};
    if (getpeername(fd, reinterpret_cast<sockaddr*>(&peer), &len) ||
        peer.ss_family != AF_UNIX || poll(&channel, 1, 0) != 0 ||
        sigprocmask(SIG_BLOCK, nullptr, &mask) || sigismember(&mask, SIGALRM) != 0 ||
        sigaction(SIGALRM, nullptr, &action) || action.sa_handler != SIG_DFL)
        throw std::runtime_error("invalid observer or alarm");
    timer_t timer{};
    const itimerspec budget{{0, 0}, {45, 0}};
    if (timer_create(CLOCK_MONOTONIC, nullptr, &timer) ||
        timer_settime(timer, 0, &budget, nullptr))
        throw std::runtime_error("worker deadline");
    return fd;
}
} // namespace live19
