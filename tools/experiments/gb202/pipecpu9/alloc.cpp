// SPDX-License-Identifier: MIT
// Linux, single-threaded. Build separately for counts and uninstrumented timing.
#include "neuro/inference_gate.hpp"
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <new>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unistd.h>

namespace {
using namespace std::chrono;
constexpr int count = 20000;
constexpr int group = 1000;
void check(bool condition, const char* why) {
    if (!condition) throw std::runtime_error(why);
}
std::string frame(int seq, int duty, bool trim = false) {
    const auto wall = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    return "NIF1 " + std::to_string(wall) + " " + std::to_string(seq) + " " +
           std::to_string(duty) + (trim ? " 1\n" : " 0\n");
}
void send(int fd, const std::string& line) {
    check(::write(fd, line.data(), line.size()) == ssize_t(line.size()), "short frame");
}

#ifdef PIPEALLOC_COUNT
struct Counts {
    std::uint64_t allocs = 0, frees = 0, bytes = 0, reads = 0, empty = 0;
} stats;
int control = -1;
bool observe = false;
ssize_t record(int fd, ssize_t n) {
    if (observe && fd == control) {
        ++stats.reads;
        if (n < 0 && errno == EAGAIN) ++stats.empty;
    }
    return n;
}
#endif
} // namespace

#ifdef PIPEALLOC_COUNT
// Link-time --wrap on new alone misses calls inside shared libstdc++.
// Replace ordinary scalar new and both delete forms in this probe only.
void* operator new(std::size_t n) {
    auto* p = std::malloc(n ? n : 1);
    if (!p) throw std::bad_alloc();
    if (observe) {
        ++stats.allocs;
        stats.bytes += n;
    }
    return p;
}
void operator delete(void* p) noexcept {
    if (p && observe) ++stats.frees;
    std::free(p);
}
void operator delete(void* p, std::size_t) noexcept { ::operator delete(p); }

extern "C" ssize_t __real_read(int, void*, std::size_t);
extern "C" ssize_t __real___read_chk(int, void*, std::size_t, std::size_t);
extern "C" ssize_t __wrap_read(int fd, void* data, std::size_t size) {
    return record(fd, __real_read(fd, data, size));
}
extern "C" ssize_t __wrap___read_chk(int fd, void* data, std::size_t size, std::size_t cap) {
    return record(fd, __real___read_chk(fd, data, size, cap));
}
#endif

int main() {
    int fds[2];
    check(::pipe(fds) == 0, "pipe");
    std::atomic<int> state{-2};
    std::ostringstream events;
    neuro::host::InferenceGate gate({}, state, nullptr, &events, fds[0]);
#ifdef PIPEALLOC_COUNT
    control = fds[0];
    const auto original = frame(2, 1000);
    observe = true;
    {
        const auto copy = original;
        check(copy == original && copy.data() != original.data(), "positive control");
    }
    observe = false;
    check(stats.allocs == 1 && stats.frees == 1 && stats.bytes == original.size() + 1,
          "observer missed known string copy");
    stats = {};
#else
    std::int64_t elapsed = 0;
#endif
    send(fds[1], frame(1, 0, true));
    check(!gate.admit_prepared() && state == 0, "initial hold");
    int seq = 2;
    for (int i = 0; i < count; i += group) {
        send(fds[1], frame(seq++, 1000));
        check(gate.admit_prepared() && state == 1000, "fresh grant");
#ifdef PIPEALLOC_COUNT
        observe = true;
#else
        const auto start = steady_clock::now();
#endif
        for (int j = 0; j < group; ++j)
            check(gate.admit_prepared(), "grant expired during block");
#ifdef PIPEALLOC_COUNT
        observe = false;
#else
        elapsed += duration_cast<nanoseconds>(steady_clock::now() - start).count();
#endif
    }
    const auto hold = seq++;
    send(fds[1], frame(hold, 0));
    send(fds[1], frame(seq, 1000));
    check(!gate.admit_prepared() && state == 0, "missed hold");
    check(gate.admit_prepared() && state == 1000, "failed to resume");
    gate.finish(gate.begin_compute());
    gate.confirm_attempt(false);
    check(::close(fds[1]) == 0, "close writer");
    check(!gate.admit_prepared() && !gate.admit_prepared() && state == -1, "EOF permitted");
    const auto log = events.str();
    const auto once = [&](const std::string& item) {
        const auto first = log.find(item);
        check(first != std::string::npos && first == log.rfind(item), "missing or repeated event");
        return first;
    };
    const auto ack = once("NDRAIN1 " + std::to_string(hold) + " ");
    const auto resumed = once("NRESUME1 " + std::to_string(seq) + " ");
    check(ack < resumed && resumed < once("NPIPE1 CLOSED "), "event order");
    check(::close(fds[0]) == 0, "close reader");
#ifdef PIPEALLOC_COUNT
    check(stats.reads == count && stats.empty == count, "missing empty read");
    check(stats.frees == stats.allocs, "unbalanced scalar allocation");
    std::cout << "empty=" << stats.empty << " allocs=" << stats.allocs
              << " frees=" << stats.frees << " bytes=" << stats.bytes << '\n';
#else
    std::cout << elapsed << '\n';
#endif
}
