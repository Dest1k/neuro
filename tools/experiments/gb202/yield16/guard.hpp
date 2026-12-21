// SPDX-License-Identifier: MIT
// Same process lifetime checks as rowcheck92/rowready8.cpp. No admission here.
#pragma once
#include "backend.hpp"
#include "../bcexit7/exit_barrier.hpp"
#include <csignal>
#include <ctime>

namespace y16 {
// Keep default termination even inside a blocked CUDA call. The external
// guard still owns revocation, actual clearance and the earlier outer deadline.
inline void arm_deadline() {
    sigset_t mask{};
    require(sigprocmask(SIG_BLOCK, nullptr, &mask) == 0, "signal mask");
    for (int sig : {SIGALRM, SIGTERM, SIGINT}) {
        struct sigaction action{};
        require(sigismember(&mask, sig) == 0 && sigaction(sig, nullptr, &action) == 0 &&
                action.sa_handler == SIG_DFL, "blocked or intercepted termination signal");
    }
    timer_t timer{};
    const itimerspec budget{{0, 0}, {6, 0}};
    require(timer_create(CLOCK_MONOTONIC, nullptr, &timer) == 0 &&
            timer_settime(timer, 0, &budget, nullptr) == 0, "cannot arm deadline");
    // Process lifetime, including reset, observer exchange and output.
}

inline void require_observer(int fd) {
    sockaddr_storage peer{};
    socklen_t size = sizeof(peer);
    pollfd channel{fd, POLLIN, 0};
    require(getpeername(fd, reinterpret_cast<sockaddr*>(&peer), &size) == 0 &&
            peer.ss_family == AF_UNIX && poll(&channel, 1, 0) == 0,
            "exit channel disconnected or unexpected data");
}


struct Worker {
    int fd;
    bool active = false;
    Worker() {
        arm_deadline();
        fd = bc_exit::channel();
        check();
    }
    void check() const { require_observer(fd); }
    void retire() {
        check();
        active = false;
        bc_exit::retire(fd, reclaim);
    }
    ~Worker() {
        if (active) {
            try { reclaim(); } catch (...) { /* Already failing, never acknowledge. */ }
        }
    }
};
} // namespace y16
