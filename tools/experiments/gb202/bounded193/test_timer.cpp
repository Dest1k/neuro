// SPDX-License-Identifier: MIT
// Observe the real one-shot clock in the generated header, without a GPU.
#include "bounded193_lifetime.hpp"
#include <iostream>
#include <string>
#include <unistd.h>

static timer_t recorded{};
static clockid_t clock_id = CLOCK_REALTIME;
extern "C" int __real_timer_create(clockid_t, sigevent*, timer_t*);
extern "C" int __wrap_timer_create(clockid_t clock, sigevent* event, timer_t* id) {
    const int rc = __real_timer_create(clock, event, id);
    if (!rc) {
        recorded = *id;
        clock_id = clock;
    }
    return rc;
}

int main() {
    int pair[2]{};
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair) ||
        setenv("NEURO_BC_EXIT_FD", std::to_string(pair[0]).c_str(), 1))
        return 1;
    itimerspec budget{};
    if (live19::arm() != pair[0] || clock_id != CLOCK_MONOTONIC ||
        timer_gettime(recorded, &budget) || timer_delete(recorded))
        return 2;
    close(pair[0]);
    close(pair[1]);
    const double seconds = budget.it_value.tv_sec + budget.it_value.tv_nsec * 1e-9;
    std::cout << "monotonic timer remaining (s): " << seconds << '\n';
    return !(seconds > 98 && seconds <= 99 &&
             !budget.it_interval.tv_sec && !budget.it_interval.tv_nsec);
}
