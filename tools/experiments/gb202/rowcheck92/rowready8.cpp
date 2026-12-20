// SPDX-License-Identifier: MIT
// Single-use Linux child of the supervised GPU0 trial. No admission logic here.
#include "../bcexit7/exit_barrier.hpp"
#include <cuda_runtime.h>
#include <charconv>
#include <csignal>
#include <cstdio>
#include <ctime>
#include <string>
#include <string_view>
#include <utility>

void check_rowarg92(cudaStream_t);

namespace {
void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void check(cudaError_t status, const char* operation) {
    if (status != cudaSuccess)
        throw std::runtime_error(std::string(operation) + ": " + cudaGetErrorString(status));
}

// Keep default termination even inside a blocked CUDA call. The external
// guard still owns revocation, actual clearance and the earlier outer deadline.
void arm() {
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

void require_observer(int fd) {
    sockaddr_storage peer{};
    socklen_t size = sizeof(peer);
    pollfd channel{fd, POLLIN, 0};
    require(getpeername(fd, reinterpret_cast<sockaddr*>(&peer), &size) == 0 &&
            peer.ss_family == AF_UNIX && poll(&channel, 1, 0) == 0,
            "exit channel disconnected or unexpected data");
}

void bind_device() {
    const char* visible = std::getenv("CUDA_VISIBLE_DEVICES");
    require(visible && std::strlen(visible) == 40 && !std::strncmp(visible, "GPU-", 4),
            "expected one full GPU UUID");
    unsigned char uuid[16]{};
    const char* at = visible + 4;
    for (int i = 0; i < 16; ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10) require(*at++ == '-', "UUID format");
        auto parsed = std::from_chars(at, at + 2, uuid[i], 16);
        require(parsed.ec == std::errc{} && parsed.ptr == at + 2, "UUID format");
        at += 2;
    }
    int count = 0;
    check(cudaGetDeviceCount(&count), "count");
    require(count == 1, "expected exactly one visible device");
    cudaDeviceProp p{};
    check(cudaGetDeviceProperties(&p, 0), "properties");
    require(p.major == 12 && p.minor == 0 && p.multiProcessorCount == 188, "unexpected GPU");
    require(std::memcmp(uuid, p.uuid.bytes, sizeof(uuid)) == 0, "UUID mismatch");
    check(cudaSetDevice(0), "select GPU0");
}
} // namespace

int main(int argc, char** argv) {
    using namespace std::literals;
    bool selected = false;
    cudaStream_t stream = nullptr;
    try {
        require(argc == 6 && argv[1] == "--rowcheck92"sv && argv[2] == "--device"sv &&
                argv[3] == "0"sv && argv[4] == "--timeout-ms"sv && argv[5] == "6000"sv,
                "requires supervised --rowcheck92 --device 0 --timeout-ms 6000");
        arm();
        const int fd = bc_exit::channel();
        require_observer(fd);
        bind_device();
        selected = true;
        cudaStream_t created = nullptr;
        check(cudaStreamCreateWithFlags(&created, cudaStreamNonBlocking), "create stream");
        stream = created;
        require_observer(fd);
        check_rowarg92(stream);
        // Never retry an uncertain destruction.
        check(cudaStreamDestroy(std::exchange(stream, nullptr)), "destroy stream");
        require_observer(fd);
        bc_exit::retire(fd, [&] {
            selected = false;
            check(cudaDeviceReset(), "reset");
        });
        require(std::puts("{\"check\":\"ROWCHECK92\",\"device\":0,\"steps\":63,\"ok\":true}") >= 0 &&
                std::fflush(stdout) == 0, "write result");
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "ROWREADY8: %s\n", e.what());
    } catch (...) {
        std::fputs("ROWREADY8: unknown failure\n", stderr);
    }
    if (stream && cudaStreamDestroy(stream) != cudaSuccess)
        std::fputs("ROWREADY8: stream cleanup failed\n", stderr);
    if (selected && cudaDeviceReset() != cudaSuccess)
        std::fputs("ROWREADY8: reset after failure failed\n", stderr);
    return 1;
}
