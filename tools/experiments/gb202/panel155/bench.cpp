#include "neuro/inference_gate.hpp"

#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unistd.h>

namespace {

using Clock = std::chrono::steady_clock;

constexpr int kCallsPerSeries = 128;
constexpr int kGroupLimit = 16;
constexpr int kInjectionAfter = 8;
constexpr int kRepetitions = 8;

std::int64_t ns(Clock::time_point from, Clock::time_point to) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(to - from).count();
}

[[noreturn]] void throw_errno(const char* what, int error) {
    throw std::runtime_error(std::string(what) + ": " + std::strerror(error));
}

void write_all(int fd, const std::string& data) {
    std::size_t offset = 0;
    while (offset < data.size()) {
        const ssize_t n = ::write(fd, data.data() + offset, data.size() - offset);
        if (n < 0) {
            if (errno == EINTR) continue;
            throw_errno("write", errno);
        }
        if (n == 0) throw std::runtime_error("write returned zero");
        offset += static_cast<std::size_t>(n);
    }
}

std::int64_t wall_ms() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

void send_frame(int fd, int sequence, int duty, int trim) {
    const std::string frame =
        "NIF1 " + std::to_string(wall_ms()) + " " +
        std::to_string(sequence) + " " + std::to_string(duty) + " " +
        std::to_string(trim) + "\n";
    write_all(fd, frame);
}

struct PipePair {
    int read_fd = -1;
    int write_fd = -1;

    PipePair() {
        int fds[2];
        if (::pipe(fds) != 0) throw_errno("pipe", errno);
        read_fd = fds[0];
        write_fd = fds[1];
    }

    ~PipePair() {
        if (write_fd >= 0) ::close(write_fd);
        if (read_fd >= 0) ::close(read_fd);
    }

    void close_checked() {
        int error = 0;
        if (write_fd >= 0) {
            const int fd = write_fd;
            write_fd = -1;
            if (::close(fd) != 0 && error == 0) error = errno;
        }
        if (read_fd >= 0) {
            const int fd = read_fd;
            read_fd = -1;
            if (::close(fd) != 0 && error == 0) error = errno;
        }
        if (error != 0) throw_errno("close", error);
    }
};

struct Result {
    std::int64_t calls = 0;
    std::int64_t issued = 0;
    std::int64_t cancelled = 0;
    std::int64_t setup_ns = 0;
    std::int64_t traffic_ns = 0;
    std::int64_t probe_ns = 0;
    std::int64_t series_ns = 0;
};

Result run_one(bool with_grant, const char* name) {
    Result result;
    std::ostringstream events;
    std::atomic<int> status{-1};
    std::atomic<std::uint64_t> tiles{0};
    std::string generation(32, '0');

    const auto setup_begin = Clock::now();
    PipePair pipe;
    const auto require = [name](bool ok, const char* what) {
        if (!ok) throw std::runtime_error(std::string(name) + ": " + what);
    };

    {
        neuro::host::InferenceGate gate(
            std::filesystem::path{}, status, nullptr, &events, pipe.read_fd,
            &tiles, generation);

        send_frame(pipe.write_fd, 1, 0, 1);
        require(!gate.permitted(true), "initial pause was admitted");
        require(status.load() == 0, "initial pause was not acknowledged");

        send_frame(pipe.write_fd, 2, 1000, 0);
        require(gate.permitted(true), "initial grant was not admitted");
        require(gate.full_duty(), "initial grant is not full duty");
        require(gate.supports_panels(), "panel support unavailable");

        result.setup_ns = ns(setup_begin, Clock::now());

        std::int64_t active_ns = 0;
        auto segment_start = Clock::now();
        bool injection_done = !with_grant;
        int group_index = 0;
        int false_calls = 0;

        while (result.calls < kCallsPerSeries) {
            const std::int64_t remaining = kCallsPerSeries - result.calls;
            const int requested =
                static_cast<int>(remaining < kGroupLimit ? remaining : kGroupLimit);
            std::int64_t group_issued = 0;
            bool began = false;
            Clock::time_point begin{};

            for (int i = 0; i < requested; ++i) {
                bool injection_call = false;
                if (with_grant && !injection_done && group_index == 0 &&
                    i == kInjectionAfter) {
                    require(group_issued == kInjectionAfter,
                            "grant injection is not after eight issued panels");
                    const auto pause = Clock::now();
                    active_ns += ns(segment_start, pause);
                    send_frame(pipe.write_fd, 3, 1000, 0);
                    const auto resume = Clock::now();
                    result.traffic_ns += ns(pause, resume);
                    segment_start = resume;
                    injection_done = true;
                    injection_call = true;
                }

                const auto call_begin = Clock::now();
                const bool available = gate.panel_available();
                const auto call_end = Clock::now();
                result.probe_ns += ns(call_begin, call_end);
                ++result.calls;

                if (!available) {
                    require(with_grant && group_index == 0 && injection_call,
                            "unexpected panel_available false");
                    ++false_calls;
                    result.cancelled += requested - group_issued;
                    break;
                }

                if (!began) {
                    begin = gate.begin_panel();
                    began = true;
                }
                ++group_issued;
                ++result.issued;
            }

            if (began) {
                gate.finish(begin);
                gate.confirm_attempt(true);
            } else {
                gate.discard_panels();
            }
            ++group_index;
        }

        const auto series_end = Clock::now();
        active_ns += ns(segment_start, series_end);
        result.series_ns = active_ns;

        require(result.calls == kCallsPerSeries, "call target not reached");
        require(injection_done, "grant was not injected");
        require(result.issued + false_calls == result.calls,
                "issue accounting mismatch");
        if (!with_grant) {
            require(false_calls == 0, "empty pipe returned false");
            require(result.cancelled == 0, "empty pipe cancelled a group");
        } else {
            require(false_calls <= 1, "more than one grant-related false");
            if (false_calls == 1) {
                require(result.cancelled == kGroupLimit - kInjectionAfter,
                        "cancellation accounting mismatch");
            }
        }
    }

    pipe.close_checked();
    return result;
}

void print_result(const char* scenario, int repetition, const Result& result) {
    std::cout << scenario << ' ' << repetition << ' ' << result.calls << ' '
              << result.issued << ' ' << result.cancelled << ' '
              << result.setup_ns << ' ' << result.traffic_ns << ' '
              << result.probe_ns << ' ' << result.series_ns << '\n';
}

}  // namespace

int main() {
    try {
        std::cout << "scenario rep calls issued cancelled setup_ns traffic_ns "
                     "probe_ns series_ns\n";
        for (int repetition = 0; repetition < kRepetitions; ++repetition) {
            if ((repetition & 1) == 0) {
                print_result("empty", repetition, run_one(false, "empty"));
                print_result("grant", repetition, run_one(true, "grant"));
            } else {
                print_result("grant", repetition, run_one(true, "grant"));
                print_result("empty", repetition, run_one(false, "empty"));
            }
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << '\n';
        return 1;
    }
}
