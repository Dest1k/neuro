// SPDX-License-Identifier: MIT
#include "neuro/inference_gate.hpp"

#include <algorithm>
#include <charconv>
#include <thread>
#include <utility>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace neuro::host {
using namespace std::chrono;
namespace {
constexpr auto interval = milliseconds(3);
constexpr std::int64_t ttl_ms = 350;

std::string read_frame(const std::filesystem::path& path) {
    char data[100];
#ifdef _WIN32
    HANDLE fd = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE |
                            FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (fd == INVALID_HANDLE_VALUE) return {};
    DWORD n = 0;
    const bool ok = GetFileType(fd) == FILE_TYPE_DISK &&
                    ReadFile(fd, data, sizeof data, &n, nullptr);
    CloseHandle(fd);
    if (!ok) return {};
#else
    const int fd = open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return {};
    struct stat s{};
    const auto n = fstat(fd, &s) == 0 && S_ISREG(s.st_mode) ? read(fd, data, sizeof data) : -1;
    close(fd);
    if (n <= 0) return {};
#endif
    return n < sizeof data ? std::string(data, n) : std::string();
}
} // namespace

Grant Heartbeat::accept(std::string_view frame, std::int64_t now_ms, std::int64_t steady_ms) {
    if (frame.size() >= 100 || frame.substr(0, 5) != "NIF1 " || frame.back() != '\n') return {};
    frame.remove_prefix(5);
    std::int64_t fields[4]{};
    for (int i = 0; i < 4; ++i) {
        const auto end = frame.find(i == 3 ? '\n' : ' ');
        if (!end || end == frame.npos || frame.front() == '-') return {};
        const auto p = std::from_chars(frame.data(), frame.data() + end, fields[i]);
        if (p.ec != std::errc{} || p.ptr != frame.data() + end) return {};
        frame.remove_prefix(end + 1);
    }
    const auto ts = fields[0], seq = fields[1], duty = fields[2], trim = fields[3];
    if (!frame.empty() || !ts || !seq || ts > now_ms || now_ms - ts >= ttl_ms ||
        duty > 1000 || trim > 1 || (trim && duty) || ts < last_stamp) return {};
    // Re-reading the same file never extends the monotonic expiry. New
    // writers use a time-based sequence and start with an explicit pause.
    if (seq == last_seq) {
        if (ts != last_stamp || duty != last.permille || bool(trim) != last.release ||
            steady_ms >= expires) return {};
        return last;
    }
    if (seq < last_seq && (ts <= last_stamp || duty)) return {};
    last_stamp = ts;
    last_seq = seq;
    expires = steady_ms + ttl_ms - (now_ms - ts);
    last = {static_cast<int>(duty), bool(trim)};
    return last;
}

InferenceGate::InferenceGate(std::filesystem::path file, std::atomic<int>& state, Reclaim drop)
    : path(std::move(file)), status(state), reclaim(drop) {
    status.store(-1);
#ifdef _WIN32
    timer = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                                   TIMER_MODIFY_STATE | SYNCHRONIZE);
#endif
}
InferenceGate::~InferenceGate() {
#ifdef _WIN32
    if (timer) CloseHandle(timer);
#endif
}

void DutyTimer::finish(Clock::time_point now, Clock::duration elapsed, int permille) {
    deadline = now;
    rate = permille;
    if (permille > 0 && permille < 1000) {
        // Long, contended device calls must pay their full cost as well.
        // Leave headroom for multiplication and a later rate conversion.
        const auto safe = std::clamp(elapsed, Clock::duration::zero(),
                                     Clock::duration::max() / 1'000'000);
        deadline += safe * (1000 - permille) / permille;
    }
}

void DutyTimer::update(Clock::time_point now, int permille) {
    // A hold still blocks all launches. Let the existing wait expire
    // normally during a hold, without banking any extra work.
    if (permille <= 0 || permille == rate) return;
    if (permille == 1000) {
        deadline = now;
    } else if (deadline > now && rate > 0 && rate < 1000) {
        // Only the unserved fraction changes rate. Round up to a clock tick.
        const auto left = (deadline - now).count() * rate;
        deadline = now + Clock::duration((left + permille - 1) / permille);
    }
    rate = permille;
}

void InferenceGate::refresh(Clock::time_point now) {
    if (now < poll) return;
    const auto frame = read_frame(path);
    now = Clock::now();
    grant = heartbeat.accept(frame, duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count(),
                             duration_cast<milliseconds>(now.time_since_epoch()).count());
    pacing.update(now, grant.permille);
    poll = now + interval;
    if (grant.permille > 0)
        poll = std::min(poll, Clock::time_point(milliseconds(heartbeat.expiry_ms())));
    if (grant.release && reclaim && !released) {
        reclaim();
        released = true;
    }
    if (grant.permille > 0) released = false;
    status.store(grant.permille);
}

void InferenceGate::rest(Clock::duration duration) {
    if (duration <= Clock::duration::zero()) return;
#ifdef _WIN32
    if (timer) {
        LARGE_INTEGER due{};
        due.QuadPart = -std::max<long long>(1, duration_cast<nanoseconds>(duration).count() / 100);
        if (SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE)) {
            WaitForSingleObject(timer, 10);
            return;
        }
    }
#endif
    std::this_thread::sleep_for(duration);
}

bool InferenceGate::permitted() {
    refresh(Clock::now());
    return grant.permille > 0;
}
bool InferenceGate::wait(const std::atomic<bool>& stop) {
    while (!stop.load()) {
        const auto now = Clock::now();
        refresh(now);
        if (grant.permille > 0 && (grant.permille == 1000 || now >= pacing.next()))
            return !stop.load();
        rest((grant.permille > 0 ? std::min(poll, pacing.next()) : poll) - Clock::now());
    }
    return false;
}

void InferenceGate::finish(Clock::time_point compute_start) {
    const auto now = Clock::now();
    pacing.finish(now, now - compute_start, grant.permille);
}
} // namespace neuro::host
