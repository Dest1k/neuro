// SPDX-License-Identifier: MIT
// Linux-only fault injection at the ppoll call site. The real gate owns all reads.
#include "neuro/inference_gate.hpp"
#include <cerrno>
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <iostream>
#include <poll.h>
#include <sstream>
#include <thread>
#include <unistd.h>

namespace {
using namespace std::chrono;
enum class Case { interrupted, stop_interrupted, stop_ready, partial, expire, error };
Case scenario;
int commands[2];
int calls;
std::atomic<bool> stop;
steady_clock::time_point interrupted, deadline;
const neuro::host::InferenceGate* observed;

void require(bool ok, const char* message) {
    if (!ok) {
        std::cerr << message << '\n';
        std::_Exit(2);
    }
}
std::string frame(int sequence, int duty) {
    const auto now = duration_cast<milliseconds>(system_clock::now().time_since_epoch());
    return "NIF1 " + std::to_string(now.count()) + " " + std::to_string(sequence) +
           " " + std::to_string(duty) + (sequence == 1 ? " 1\n" : " 0\n");
}
void send(const std::string& data) {
    require(::write(commands[1], data.data(), data.size()) == ssize_t(data.size()), "write");
}
} // namespace

extern "C" int __real_ppoll(pollfd*, nfds_t, const timespec*, const sigset_t*);
extern "C" int __wrap_ppoll(pollfd* fds, nfds_t count, const timespec* wait, const sigset_t* mask) {
    require(count == 1 && fds[0].fd == commands[0] && fds[0].events == POLLIN, "wrong channel");
    require(wait && !wait->tv_sec && wait->tv_nsec > 0 && wait->tv_nsec <= 3000000, "deadline");
    ++calls;
    if (scenario == Case::expire)
        return __real_ppoll(fds, count, wait, mask);
    if (scenario == Case::interrupted && calls == 1) {
        deadline = observed->control_deadline(steady_clock::time_point::max());
        std::this_thread::sleep_for(microseconds(250));
        interrupted = steady_clock::now();
        errno = EINTR;
        return -1;
    }
    if (scenario == Case::interrupted) {
        // A descheduled owner may already have reached the next refresh.
        // A retry within this period must use the original remaining budget.
        const auto current = observed->control_deadline(steady_clock::time_point::max());
        if (deadline == current)
            require(nanoseconds(wait->tv_nsec) <= deadline - interrupted, "EINTR extended timeout");
        else
            require(steady_clock::now() >= deadline, "premature refresh");
    }
    if (scenario == Case::stop_interrupted) {
        stop.store(true);
        errno = EINTR;
        return -1;
    }
    require(calls == (scenario == Case::interrupted ? 2 : 1), "unexpected extra wait");
    if (scenario == Case::partial) {
        auto bytes = frame(2, 1000);
        bytes.pop_back();
        send(bytes);
    } else {
        send(frame(2, 1000));
    }
    if (scenario == Case::error) {
        errno = EIO;
        return -1; // fall back to the existing timer, then re-read the pipe
    }
    if (scenario == Case::stop_ready) stop.store(true);
    return __real_ppoll(fds, count, wait, mask);
}

static void exercise(Case mode) {
    scenario = mode;
    calls = 0;
    stop.store(false);
    require(!::pipe(commands), "pipe");
    {
        std::atomic<int> state{-2};
        std::ostringstream events;
        neuro::host::InferenceGate gate({}, state, nullptr, &events, commands[0]);
        observed = &gate;
        const auto issued = steady_clock::now();
        send(frame(1, 0));
        require(!gate.admit_prepared() && state == 0, "startup HOLD");
        const auto initial = events.str();
        const bool loss = mode == Case::partial || mode == Case::expire;
        std::thread observer;
        if (loss) {
            observer = std::thread([&] {
                while (state.load() == 0) std::this_thread::sleep_for(milliseconds(1));
                stop.store(true);
            });
        }
        const bool granted = gate.wait(stop);
        if (observer.joinable()) observer.join();
        require(calls > 0, "wake path was not compiled");
        if (loss) {
            require(!granted && state == -1, "failed to revoke on loss");
            const auto closed = events.str().find("NPIPE1 CLOSED ");
            if (mode == Case::partial) {
                require(closed == initial.size() && events.str().rfind("NPIPE1 CLOSED ") == closed,
                        "partial grant must break the pipe exactly once");
                send(frame(2, 1000));
                require(!gate.admit_prepared() && state == -1, "broken pipe reattached");
            } else {
                require(closed == std::string::npos && events.str() == initial, "expiry became EOF");
                // Heartbeat compares whole millisecond ticks. The two clock
                // conversions can each round down by less than one tick.
                require(steady_clock::now() - issued >= milliseconds(348), "premature expiry");
                send(frame(2, 1000));
                require(gate.admit_prepared(), "fresh grant lost after expiry");
            }
        } else if (mode == Case::stop_ready || mode == Case::stop_interrupted) {
            require(!granted && calls == 1 && state == 0 && events.str() == initial, "stop lost");
        } else {
            require(granted && state == 1000, "lost grant after interrupted or failed wait");
            send(frame(3, 0));
            require(!gate.admit_prepared() && state == 0 &&
                    events.str().find("NDRAIN1 3 ") != std::string::npos, "lost final revocation");
        }
        require(events.str().find("NRESUME1") == std::string::npos, "invented completion");
        observed = nullptr;
    }
    ::close(commands[0]);
    ::close(commands[1]);
}

int main() {
    alarm(6);
    for (auto mode : {Case::interrupted, Case::stop_interrupted, Case::stop_ready,
                      Case::partial, Case::expire, Case::error})
        exercise(mode);
    std::cout << "six Linux HOLD wake controls passed\n";
}
