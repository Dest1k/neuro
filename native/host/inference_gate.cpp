// SPDX-License-Identifier: MIT
#include "neuro/inference_gate.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <mutex>
#include <ostream>
#include <stdexcept>
#include <thread>
#include <utility>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <io.h>
#else
#include <cerrno>
#include <fcntl.h>
#if defined(__linux__)
#include <poll.h>
#endif
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace neuro::host {
using namespace std::chrono;
namespace {
constexpr auto interval = milliseconds(3);
constexpr std::int64_t ttl_ms = 350;
std::mutex progress_output;

#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
#ifndef __linux__
#error "NEURO_DECODE_ONCE requires the Linux synchronous pipe worker"
#endif
// One worker process per rank. Never reset this on gate reconstruction.
// The first positive record reserves the only opportunity, even if stale,
// superseded before admission, or a protocol mismatch. No GRANT renewal.
std::atomic<bool> pulse_reserved{false};
constexpr std::int64_t pulse_ms = 5;
#endif

bool write_locked(std::ostream& out, const std::string& line) {
    out << line << '\n' << std::flush;
    return bool(out);
}

std::int64_t ns(steady_clock::time_point at) {
    return duration_cast<nanoseconds>(at.time_since_epoch()).count();
}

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

struct Record {
    std::int64_t ts, seq, duty, trim;
};

bool parse_record(std::string_view frame, Record& out) {
    if (frame.size() >= 100 || frame.substr(0, 5) != "NIF1 " || frame.back() != '\n') return false;
    frame.remove_prefix(5);
    std::int64_t fields[4]{};
    for (int i = 0; i < 4; ++i) {
        const auto end = frame.find(i == 3 ? '\n' : ' ');
        if (!end || end == frame.npos || frame.front() == '-') return false;
        const auto p = std::from_chars(frame.data(), frame.data() + end, fields[i]);
        if (p.ec != std::errc{} || p.ptr != frame.data() + end) return false;
        frame.remove_prefix(end + 1);
    }
    const auto ts = fields[0], seq = fields[1], duty = fields[2], trim = fields[3];
    if (!frame.empty() || !ts || !seq || duty > 1000 || trim > 1 || (trim && duty)) return false;
    out = {ts, seq, duty, trim};
    return true;
}
} // namespace

// A fresh anonymous pipe binds a single worker to one owner. Only this
// compute thread reads the descriptor. A broken stream cannot reattach or
// fall back to a file. The owner writes one complete short record at a time.
class PermitPipe {
    const int fd;
#ifdef _WIN32
    HANDLE handle;
#endif
    std::string queued, last;
    // The following records stay in queued. A bounded lookahead retains
    // their original TTL without advancing the ordered ACK/seen cursor.
    std::array<Heartbeat, 16> previews{};
    // A read can also contain frames beyond the first trim, grant or
    // preview limit. All unexamined bytes belong to the most recent read.
    std::int64_t received_wall = 0, received_steady = 0;
    std::int64_t seq = 0, timestamp = 0;
    bool broken = false;

#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    steady_clock::time_point held_until{}, pulse_until{};
    bool prepared = false, consumed = false;

    void observe_positive(const Record& record) {
        pulse_until = {};
        if (pulse_reserved.exchange(true) || !prepared || record.duty != 1) return;
        // NIF1 is stamped in wall milliseconds. Subtract a full tick for
        // truncation, then pin the remaining interval to the first read.
        // The preceding acknowledged HOLD must still cover admission.
        const auto age = received_wall - record.ts;
        if (age < 0 || age >= pulse_ms - 1) return;
        pulse_until = std::min(held_until, steady_clock::time_point(
            milliseconds(received_steady + pulse_ms - 1 - age)));
    }
#endif

    void stamp_read() {
        received_steady = duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
        received_wall = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    }

    bool start_timer(Heartbeat& timer, std::string_view line, const Record& record) const {
        if (timer.sequence() != record.seq)
            timer.accept(line, received_wall, received_steady);
        return timer.sequence() == record.seq;
    }

    std::string lost() {
        broken = true;
        last.clear();
        queued.clear();
        return {};
    }

    // 0 means no new bytes. EOF, overflow and any I/O error are fail-closed.
    int receive(char* data, int size) const {
#ifdef _WIN32
        DWORD available = 0, n = 0;
        if (!PeekNamedPipe(handle, nullptr, 0, nullptr, &available, nullptr) ||
            available > static_cast<DWORD>(size)) return -1;
        if (!available) return 0;
        if (!ReadFile(handle, data, available, &n, nullptr) || n != available) return -1;
        return static_cast<int>(n);
#else
        const auto n = ::read(fd, data, size);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return 0;
        return n > 0 ? static_cast<int>(n) : -1;
#endif
    }
public:
    explicit PermitPipe(int descriptor) : fd(descriptor) {
#ifdef _WIN32
        handle = reinterpret_cast<HANDLE>(_get_osfhandle(fd));
        if (handle == INVALID_HANDLE_VALUE || GetFileType(handle) != FILE_TYPE_PIPE)
            throw std::invalid_argument("control needs a private pipe");
#else
        struct stat info{};
        const int flags = fcntl(fd, F_GETFL);
        if (flags < 0 || fstat(fd, &info) || !S_ISFIFO(info.st_mode) ||
            (flags & O_ACCMODE) != O_RDONLY || fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0)
            throw std::invalid_argument("control needs a private read pipe");
#endif
    }

    bool failed() const noexcept { return broken; }
    void discard() { last.clear(); }

#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    void acknowledged(std::int64_t expiry_ms) {
        // A GRANT already buffered with this HOLD cannot reflect its ACK.
        held_until = queued.empty() ? steady_clock::time_point(milliseconds(expiry_ms))
                                    : steady_clock::time_point{};
        pulse_until = {};
    }

    void invalidate_preparation(steady_clock::time_point now, Grant sample) {
        if (prepared && (sample.release || sample.permille < 0 || now >= held_until))
            pulse_reserved.store(true);
    }

    bool warm() const {
        return !broken && !pulse_reserved.load() && steady_clock::now() < held_until;
    }

    bool mark_prepared() {
        pollfd watch{fd, POLLIN, 0};
        if (prepared || !queued.empty() || ::poll(&watch, 1, 0) != 0 || !warm())
            return false;
        prepared = true;
        return true;
    }

    bool candidate() const {
        return !consumed && steady_clock::now() < pulse_until;
    }

    bool consume() {
        if (!candidate()) return false;
        consumed = true; // cancellation after admission still spends the pulse
        return true;
    }

    bool enter_once() {
        // A ticket recheck separates final admission from callback entry.
        // Fail closed on intervening data, EOF or loss of the time budget.
        const auto limit = std::exchange(pulse_until, steady_clock::time_point{});
        pollfd watch{fd, POLLIN, 0};
        return consumed && !broken && queued.empty() && ::poll(&watch, 1, 0) == 0
               && steady_clock::now() < limit;
    }
#endif

    // A scheduling hint only. Leave validation, deadlines and consumption
    // to read_latest on the next visit by the sole issuer.
    bool buffered_hold() const {
        const auto end = queued.find('\n');
        Record record;
        return end != std::string::npos &&
               parse_record(std::string_view(queued).substr(0, end + 1), record) &&
               record.duty == 0;
    }

    // Do not dequeue a suffix while a proof-stage HOLD is pending.
    bool still_open() {
        if (broken) return false;
#if defined(__linux__)
        pollfd watch{fd, 0, 0};
        const int rc = ::poll(&watch, 1, 0);
        if (rc != 0) { lost(); return false; } // HUP, invalid fd or uncertain state
#endif
        return true;
    }

#if defined(__linux__) && defined(NEURO_PIPE_WAKE)
    // Readiness only. The single issuer still consumes and validates every frame.
    bool ready_until(steady_clock::time_point deadline, const std::atomic<bool>& stop) const {
        if (broken) return false;
        if (!queued.empty()) return true;
        pollfd watch{fd, POLLIN, 0};
        while (!stop.load()) {
            const auto left = duration_cast<nanoseconds>(deadline - steady_clock::now());
            if (left <= nanoseconds::zero()) return false;
            const timespec timeout{0, static_cast<long>(left.count())}; // at most 3 ms
            const int rc = ::ppoll(&watch, 1, &timeout, nullptr);
            if (rc >= 0) return rc > 0; // includes HUP/ERR/NVAL: read_latest fails closed
            if (errno != EINTR) return false; // sleep out the existing deadline
        }
        return false;
    }
#endif

    bool valid_next(std::string_view line, Record& record, std::int64_t prior,
                    std::int64_t stamp) const {
        return parse_record(line, record) && record.seq - 1 == prior && record.ts >= stamp &&
               (prior || (!record.duty && record.trim)) &&
               record.ts <= duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    }

    // Only while proof is pending behind a warm HOLD. Do not look past
    // a GRANT, consume the suffix or let a preview authorize a callback.
    bool following_release() {
        auto prior = seq, stamp = timestamp;
        std::size_t offset = 0;
        for (std::size_t i = 0; i < previews.size(); ++i) {
            if (offset == queued.size()) {
                char buffer[4096];
                const int room = static_cast<int>(sizeof buffer - offset); // offset <= 15 * 99
                const int n = receive(buffer, room);
                if (!n) return false;
                if (n < 0 || n >= room || buffer[n - 1] != '\n') { lost(); return true; }
                // Every earlier frame already has its own timer, so the
                // receipt stamp can now cover just the newly appended bytes.
                stamp_read();
                queued.append(buffer, n);
            }
            const auto nl = queued.find('\n', offset);
            if (nl == std::string::npos) { lost(); return true; }
            const auto line = std::string_view(queued).substr(offset, nl - offset + 1);
            Record record;
            if (!valid_next(line, record, prior, stamp)) { lost(); return true; }
            auto& timer = previews[record.seq % previews.size()];
            if (!start_timer(timer, line, record)) { lost(); return true; }
            const auto now = steady_clock::now();
            const auto sample = timer.accept(line,
                duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count(),
                duration_cast<milliseconds>(now.time_since_epoch()).count());
            if (sample.release || record.duty) return sample.release;
            prior = record.seq;
            stamp = record.ts;
            offset = nl + 1;
        }
        return false;
    }

    std::string read_latest(Heartbeat* proof = nullptr) {
        if (broken) return {};
        // Returning a hold early is safe and preserves its acknowledgement.
        // Never admit a grant while a later revocation could be queued.
        char buffer[4096];
        int remaining = sizeof buffer;
        for (;;) {
            if (queued.empty()) {
                const int n = receive(buffer, remaining);
                if (n < 0 || n >= remaining) return lost();
                if (!n) return last;
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
                stamp_read();
#else
                if (proof) stamp_read();
#endif
                remaining -= n;
                queued.assign(buffer, n);
                if (queued.back() != '\n') return lost();
            }
            const auto nl = queued.find('\n');
            if (nl == std::string::npos || nl >= 99) return lost();
            auto line = queued.substr(0, nl + 1);
            queued.erase(0, nl + 1);
            Record record;
            if (!valid_next(line, record, seq, timestamp)) return lost();
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
            // Inspect every record, including grants hidden by a later one.
            if (record.duty) observe_positive(record);
#endif
            if (proof) {
                auto& timer = previews[record.seq % previews.size()];
                if (!start_timer(timer, line, record)) return lost();
                *proof = std::exchange(timer, Heartbeat{}); // revalidate at ordered consumption
            }
            seq = record.seq;
            timestamp = record.ts;
            last = std::move(line);
            if (!record.duty) return last;
        }
    }
};

bool write_progress_line(std::ostream& out, const std::string& line) {
    const std::lock_guard<std::mutex> lock(progress_output);
    return write_locked(out, line);
}

bool write_progress_sample(std::ostream& out, const std::atomic<std::uint64_t>& tiles,
                           const std::atomic<int>& duty) {
    // Sample under the ACK output lock. A descheduled console may otherwise
    // stamp the previous tile count or duty after the drain it preceded.
    const std::lock_guard<std::mutex> lock(progress_output);
    const auto completed = tiles.load();
    const auto stamp = ns(steady_clock::now());
    return write_locked(out, "NPROG1 " + std::to_string(stamp) + " " +
                        std::to_string(completed) + " " + std::to_string(duty.load()));
}

Grant Heartbeat::accept(std::string_view frame, std::int64_t now_ms, std::int64_t steady_ms) {
    Record record;
    if (!parse_record(frame, record)) return {};
    const auto [ts, seq, duty, trim] = record;
    if (ts < last_stamp) return {};
    if (ts > now_ms) {
        if (seq == last_seq && ts == last_stamp) last = {};
        return {};
    }
    // Re-reading the same record never extends the monotonic expiry. New
    // writers use a time-based sequence and start with an explicit pause.
    if (seq == last_seq) {
        if (now_ms - ts >= ttl_ms || steady_ms >= expires) last = {};
        if (ts != last_stamp || duty != last.permille || bool(trim) != last.release) return {};
        return last;
    }
    if (seq < last_seq && (ts <= last_stamp || duty)) return {};
    last_stamp = ts;
    last_seq = seq;
    // Consume a late generation even when its first read is stale. A wall
    // clock correction must never revive it without a fresh publication.
    if (now_ms - ts >= ttl_ms) {
        expires = steady_ms;
        last = {};
        return {};
    }
    expires = steady_ms + ttl_ms - (now_ms - ts);
    last = {static_cast<int>(duty), bool(trim)};
    return last;
}

InferenceGate::InferenceGate(std::filesystem::path file, std::atomic<int>& state, Reclaim drop,
                             std::ostream* drain_events, int pipe_fd,
                             const std::atomic<std::uint64_t>* tiles, std::string generation)
    : path(std::move(file)), status(state), reclaim(drop), events(drain_events),
      drain_tiles(tiles), worker_generation(std::move(generation)) {
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    if (!events || pipe_fd < 0 || !tiles)
        throw std::invalid_argument("single decode attempt requires NDRAIN2 on a private pipe");
#endif
    if (drain_tiles || !worker_generation.empty()) {
        if (!drain_tiles || !events || pipe_fd < 0 || worker_generation.size() != 32 ||
            worker_generation.find_first_not_of("0123456789abcdef") != std::string::npos)
            throw std::invalid_argument("invalid drain snapshot source or worker generation");
    }
    if (pipe_fd >= 0) {
        if (!path.empty()) throw std::invalid_argument("ambiguous inference control source");
        pipe = std::make_unique<PermitPipe>(pipe_fd);
    }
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

void InferenceGate::enable_proof_service() {
#ifndef __linux__
    throw std::logic_error("proof service requires Linux");
#else
    if (!events || !pipe) throw std::invalid_argument("proof service requires a drain pipe");
    proof_mode = true;
#endif
}

void InferenceGate::report_closure() {
    if (pipe && pipe->failed() && events && !closure_reported) {
        closure_reported = true;
        if (!write_progress_line(*events, "NPIPE1 CLOSED " + std::to_string(ns(Clock::now()))))
            throw std::runtime_error("pipe closure event write failed");
    }
}

void InferenceGate::abort_proof() {
    if (!proof_mode) throw std::logic_error("proof service disabled");
    // No NRESUME or successful drain on an invalid proof or failed control.
    lost_pending = true;
    status.store(-1);
    pipe->still_open();
    report_closure();
}

void InferenceGate::service_proof() {
    if (!proof_mode || !current.submit || !current.done)
        throw std::logic_error("proof service outside completed compute");
    // Only the issuer samples the heartbeat. Save the first HOLD, including
    // its original expiry. Keep the public duty and pending resume untouched.
    auto frame = held_seen ? held_frame : pipe->read_latest(&heartbeat);
    if (!frame.empty() && !pipe->still_open()) frame.clear();
    const auto now = Clock::now();
    const auto sample = heartbeat.accept(frame,
        duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count(),
        duration_cast<milliseconds>(now.time_since_epoch()).count());
    if (sample.permille > 0) return;
    if (sample.permille < 0) {
        // Keep admission closed, but allow a later fresh HOLD or EOF to
        // be observed instead of repeatedly sampling an expired frame.
        lost_pending = true;
        held_seen = 0;
        held_frame.clear();
        pipe->discard();
    } else if (!held_seen) {
        held_seen = ns(Clock::now());
        held_frame = std::move(frame);
    }
    // Compute is synchronized and the lease is gone. Panel preparation uses
    // host data disjoint from reclaim. A warm HOLD can be followed by trim
    // in the same read or on a later tick. Only reclaim may run ahead.
    if (reclaim && !released && (sample.release || pipe->following_release())) {
        reclaim();
        released = true;
    }
}

void InferenceGate::refresh(Clock::time_point now, std::int64_t* read_ns) {
    if (now < poll) return;
    if (events && current.submit)
        throw std::logic_error("cannot acknowledge an unfinished compute");
    const auto previous = heartbeat.sequence();
    // A grant can lapse during proof while the displayed duty is still
    // positive. Preserve that transition for the next actual completion.
    const bool paused = grant.permille <= 0 || lost_pending;
    const auto before_read = read_ns ? Clock::now() : Clock::time_point{};
    lost_pending = false;
    const auto captured = std::exchange(held_seen, 0);
    auto frame = captured ? std::move(held_frame) :
                 pipe ? pipe->read_latest(proof_mode ? &heartbeat : nullptr) : read_frame(path);
    if (captured && !pipe->still_open()) frame.clear();
    now = Clock::now();
    if (read_ns) *read_ns = duration_cast<nanoseconds>(now - before_read).count();
    const auto sample = [&](Clock::time_point stamp) {
        return heartbeat.accept(frame, duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count(),
                                duration_cast<milliseconds>(stamp.time_since_epoch()).count());
    };
    grant = sample(now);
    if (pipe && grant.permille < 0) pipe->discard();
    report_closure();
    const bool new_hold = events && grant.permille == 0 && (captured || heartbeat.sequence() != previous);
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    pipe->invalidate_preparation(now, grant);
    // A denied GRANT closes local admission but must never forge a HOLD ACK.
    if (grant.permille > 0 && (grant.permille != 1 || !pipe->candidate()))
        grant = {0, false};
#endif
    const auto seen = captured ? captured : new_hold ? ns(Clock::now()) : 0;
    pacing.update(now, grant.permille);
    poll = now + interval;
    if (grant.permille > 0)
        poll = std::min(poll, Clock::time_point(milliseconds(heartbeat.expiry_ms())));
    const auto reclaim_if_due = [&] {
        if (grant.release && reclaim && !released) {
            try {
                reclaim();
            } catch (...) {
                // A failed release must not leave the previous grant on display.
                status.store(-1);
                throw;
            }
            released = true;
        }
    };
    reclaim_if_due();
    if (grant.permille > 0) released = false;
    if (events) {
        if (grant.permille <= 0) pending_resume = 0;
        else if (paused) pending_resume = heartbeat.sequence();
        // Only this thread can admit work. A synchronous callback has already
        // returned here, including its readback, or there has been no work.
        if (new_hold) {
            std::unique_lock<std::mutex> lock(progress_output);
            // The synchronous issuer is the sole writer of the tile count.
            // The output lock also orders this observation against NPROG1.
            const auto completed = drain_tiles ? drain_tiles->load() : 0;
            // Reclaim or contention on the output lock may outlast this HOLD.
            // Recheck the same frame at the ACK stamp, preserving its original
            // monotonic expiry and any later commands already in the pipe.
            // A Linux writer can vanish during reclaim even without a proof worker.
            if (pipe && !pipe->still_open()) {
                grant = {};
                status.store(-1);
                lock.unlock();
                reclaim_if_due();
                report_closure();
                return;
            }
            const auto stamp = Clock::now();
            grant = sample(stamp);
            if (grant.permille != 0) {
                if (pipe) pipe->discard();
                status.store(-1);
                lock.unlock();
                reclaim_if_due();
                return;
            }
            const auto ack = ns(stamp);
            auto line = (drain_tiles ? "NDRAIN2 " : "NDRAIN1 ") + std::to_string(heartbeat.sequence()) +
                    " " + std::to_string(seen) + " " + std::to_string(last.admitted) +
                    " " + std::to_string(last.submit) + " " + std::to_string(last.done) +
                    " " + std::to_string(ack);
            if (drain_tiles) line += " " + std::to_string(completed) + " " + worker_generation;
            if (!write_locked(*events, line))
                throw std::runtime_error("drain event write failed");
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
            pipe->acknowledged(heartbeat.expiry_ms());
#endif
            // The next HOLD may already have been read during proof.
            // Avoid a full polling interval between ordered acknowledgements.
            if (proof_mode && pipe->buffered_hold()) poll = {};
            status.store(0);
            return;
        }
    }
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

void InferenceGate::service_control() {
    refresh(Clock::now());
}

#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
bool InferenceGate::warm_hold() {
    if (current.submit || lost_pending) return false;
    poll = {};
    refresh(Clock::now());
    return grant.permille == 0 && !grant.release && pipe->warm();
}

bool InferenceGate::signal_prepared() {
    if (!warm_hold()) return false;
    const std::lock_guard<std::mutex> lock(progress_output);
    if (!pipe->mark_prepared()) return false;
    try {
        if (!write_locked(*events, "NPREP1 " + std::to_string(heartbeat.sequence()) +
                          " " + std::to_string(ns(Clock::now())) + " " + worker_generation))
            throw std::runtime_error("CPU preparation event write failed");
    } catch (...) {
        pulse_reserved.store(true);
        throw;
    }
    poll = {};
    return true;
}
#endif

bool InferenceGate::permitted() {
    return permitted(false);
}

bool InferenceGate::permitted(bool force_refresh) {
    if (proof_mode && (current.submit || lost_pending)) return false;
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    force_refresh = true; // check for revocation before preparing work
#endif
    if (force_refresh) poll = {};
    service_control();
    return grant.permille > 0;
}

bool InferenceGate::admit_prepared(std::int64_t* read_ns) {
    if (proof_mode && (current.submit || lost_pending)) return false;
    // Polling may be cached while waiting. The final check must observe
    // revocation during preparation even when drain reporting is disabled.
    poll = {};
    refresh(Clock::now(), read_ns);
    if (grant.permille <= 0) return false;
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    poll = {}; // never return a cached positive grant after admission
    if (!pipe->consume()) return false;
#endif
    if (events) current.admitted = ns(Clock::now());
    return true;
}

steady_clock::time_point InferenceGate::begin_compute() {
#if defined(NEURO_DECODE_ONCE) && NEURO_DECODE_ONCE
    if (!current.admitted || current.submit || grant.permille != 1)
        throw std::logic_error("single decode attempt requires fresh admission");
    if (!pipe->enter_once()) {
        status.store(-1);
        current = {};
        pending_resume = 0;
        throw PulseCancelled{};
    }
#endif
    const auto begin = Clock::now();
    if (events) current.submit = ns(begin); // Host proxy, not a CUDA kernel timestamp.
    return begin;
}

bool InferenceGate::wait(const std::atomic<bool>& stop) {
    if (proof_mode && (current.submit || lost_pending)) return false;
    while (!stop.load()) {
        const auto now = Clock::now();
        refresh(now);
        if (grant.permille > 0 && (grant.permille == 1000 || now >= pacing.next()))
            return !stop.load();
#if defined(__linux__) && defined(NEURO_PIPE_WAKE)
        if (pipe && grant.permille == 0) {
            if (pipe->ready_until(poll, stop)) {
                poll = {}; // resume via the stop check and the ordinary refresh
                continue;
            }
            if (stop.load()) return false;
        }
#endif
        rest((grant.permille > 0 ? std::min(poll, pacing.next()) : poll) - Clock::now());
    }
    return false;
}

steady_clock::time_point InferenceGate::finish(Clock::time_point compute_start) {
    const auto now = Clock::now();
    pacing.finish(now, now - compute_start, grant.permille);
    if (events) current.done = ns(now);
    return now;
}

void InferenceGate::confirm_attempt(bool check_hold) {
    // Cancellation before callback entry is not work. The callback may also
    // return invalid buffers without throwing, so defer publication until
    // the coordinator has checked its result, keeping the actual return time.
    if (!events || !current.submit) return;
    if (!current.done) throw std::logic_error("cannot confirm an unfinished compute");
    if (pending_resume) {
        if (!write_progress_line(*events, "NRESUME1 " + std::to_string(pending_resume) +
                                 " " + std::to_string(current.done) + " " +
                                 std::to_string(current.admitted) + " " + std::to_string(last.done)))
            throw std::runtime_error("resume event write failed");
        pending_resume = 0;
    }
    last = current;
    current = {};
    if (check_hold || held_seen || lost_pending) {
        // A verified hit may block on durable storage or a full submit queue.
        // Check for a queued hold now, without admitting another callback.
        poll = {};
        refresh(Clock::now());
#if defined(__linux__) && defined(NEURO_PIPE_RECHECK)
    } else if (pipe) {
        // A short callback can queue HOLD inside the cached grant period.
        // Let the next wait read it after miss accounting and before claim.
        poll = {};
#endif
    }
}
} // namespace neuro::host
