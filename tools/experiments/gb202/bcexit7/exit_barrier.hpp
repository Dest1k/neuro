// SPDX-License-Identifier: MIT
// Experimental Linux measurement worker only. This is not a GPU lease.
#pragma once
#include <charconv>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <poll.h>
#include <stdexcept>
#include <sys/socket.h>

namespace bc_exit {
inline int channel() {
    const char* text = std::getenv("NEURO_BC_EXIT_FD");
    int fd = -1;
    if (!text || !*text || *text == '0') throw std::runtime_error("missing exit descriptor");
    const char* end = text + std::strlen(text);
    const auto parsed = std::from_chars(text, end, fd);
    int kind = 0, domain = 0;
    socklen_t len = sizeof(kind);
    if (parsed.ec != std::errc{} || parsed.ptr != end || fd < 3 ||
        getsockopt(fd, SOL_SOCKET, SO_TYPE, &kind, &len) || kind != SOCK_SEQPACKET ||
        getsockopt(fd, SOL_SOCKET, SO_DOMAIN, &domain, &len) || domain != AF_UNIX)
        throw std::runtime_error("invalid exit channel");
    return fd;
}

// Run only after join. A failed reset must never send a release notification.
template<class Reclaim>
void retire(int fd, Reclaim reclaim) {
    reclaim();
    using Clock = std::chrono::steady_clock;
    const auto until = Clock::now() + std::chrono::milliseconds(300);
    if (send(fd, "D", 1, MSG_NOSIGNAL | MSG_DONTWAIT) != 1 || shutdown(fd, SHUT_WR))
        throw std::runtime_error("exit request failed");
    pollfd event{fd, POLLIN, 0};
    char reply[2]{};
    if (poll(&event, 1, 300) != 1 || !(event.revents & POLLIN) ||
        (event.revents & (POLLERR | POLLNVAL)) ||
        recv(fd, reply, sizeof(reply), MSG_DONTWAIT) != 1 || reply[0] != 'E' ||
        Clock::now() >= until)
        throw std::runtime_error("missing observer release");
}
} // namespace bc_exit
