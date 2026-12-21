// SPDX-License-Identifier: MIT
#include "neuro/inference_gate.hpp"
#include "neuro/compute_suspend.hpp"
#include <fstream>
#include <thread>
#include <iostream>
#include <sstream>
#include <stdexcept>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#else
#include <unistd.h>
#endif

using namespace neuro::host;
using namespace std::chrono;
namespace {
int trims;
void release() noexcept { ++trims; }
void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

struct ControlPair {
    int fds[2]{-1, -1};
    ControlPair() {
#ifdef _WIN32
        require(!_pipe(fds, 4096, _O_BINARY), "create control pipe");
#else
        require(!::pipe(fds), "create control pipe");
#endif
    }
    static void close_end(int& fd) {
        if (fd < 0) return;
#ifdef _WIN32
        _close(fd);
#else
        close(fd);
#endif
        fd = -1;
    }
    ~ControlPair() { close_end(fds[0]); close_end(fds[1]); }
    void send(const std::string& line) const {
#ifdef _WIN32
        const int n = _write(fds[1], line.data(), static_cast<unsigned>(line.size()));
#else
        const auto n = write(fds[1], line.data(), line.size());
#endif
        require(n > 0 && static_cast<std::size_t>(n) == line.size(), "write control pipe");
    }
};

void check_pipe(bool emit_snapshots = false) {
    const auto frame = [](int seq, int rate, int age = 0, bool trim = false) {
        const auto now = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        return "NIF1 " + std::to_string(now - age) + " " + std::to_string(seq)
             + " " + std::to_string(rate) + (seq == 1 || trim ? " 1\n" : " 0\n");
    };
    std::atomic<int> state{-2};
#if defined(__linux__)
    // The writer can disappear after reading HOLD, including inside the
    // synchronous reclaim callback. Test both sides of that callback.
    for (bool during_reclaim : {true, false}) {
        ControlPair pair;
        std::ostringstream events;
        std::atomic<std::uint64_t> tiles{0};
        static int* close_on_release = nullptr;
        const auto drop = [] {
            if (close_on_release) ControlPair::close_end(*close_on_release);
            release();
        };
        InferenceGate gate({}, state, drop, &events, pair.fds[0], &tiles, std::string(32, 'c'));
        pair.send(frame(1, 0));
        pair.send(frame(2, 1000));
        require(!gate.admit_prepared() && gate.admit_prepared(), "initial HOLD and GRANT");
        const auto before = trims;
        gate.finish(gate.begin_compute());
        pair.send(frame(3, 0, 0, true));
        const auto initial = events.str();
        bool refused = false;
        try { gate.admit_prepared(); } catch (const std::logic_error&) { refused = true; }
        require(refused && initial == events.str() && trims == before, "ACK before confirmation");
        if (during_reclaim) close_on_release = &pair.fds[1];
        else ControlPair::close_end(pair.fds[1]);
        tiles = 128;
        gate.confirm_attempt(true);
        close_on_release = nullptr;
        const auto log = events.str();
        require(state == -1 && log.find("NRESUME1 2 ") != std::string::npos &&
                log.find("NDRAIN2 3 ") == std::string::npos &&
                log.find("NPIPE1 CLOSED ") != std::string::npos &&
                !gate.admit_prepared() && events.str() == log && trims == before + 1,
                during_reclaim ? "lost pipe during reclaim" : "lost pipe after HOLD");
    }
#endif
    for (bool hit : {false, true}) {
        ControlPair pair;
        std::ostringstream events;
        std::atomic<std::uint64_t> tiles{0};
        const std::string generation(32, 'b');
        InferenceGate gate({}, state, nullptr, &events, pair.fds[0], &tiles, generation);
        pair.send(frame(1, 0));
        pair.send(frame(2, 1000));
        require(!gate.admit_prepared() && gate.admit_prepared(), "missing initial state");
        const auto done = gate.finish(gate.begin_compute());
        pair.send(frame(3, 0));
        if (hit) tiles.store(61440);
        gate.confirm_attempt(hit);
        if (!hit) {
            // A miss is accounted after confirmation but before the next refresh.
            tiles.store(61440);
            require(!gate.admit_prepared(), "miss retained grant");
        }
        pair.send(frame(4, 0));
        require(!gate.admit_prepared() && state == 0, "renewal lost hold");
        std::istringstream lines(events.str());
        for (int seq = 1; seq <= 4; ++seq) {
            std::string line;
            require(bool(std::getline(lines, line)), "missing drain line");
            if (seq == 2) {
                require(line.rfind("NRESUME1 2 ", 0) == 0, "missing resume before drain");
                continue;
            }
            std::istringstream row(line);
            std::string tag, id, extra;
            std::int64_t n, seen, admit, submit, completed, ack, count;
            require(bool(row >> tag >> n >> seen >> admit >> submit >> completed >> ack >> count >> id)
                        && !(row >> extra) && tag == "NDRAIN2" && n == seq && id == generation
                        && count == (seq == 1 ? 0 : 61440) && seen <= ack
                        && completed == (seq == 1 ? 0 : duration_cast<nanoseconds>(done.time_since_epoch()).count()),
                    "wrong snapshot at ACK");
        }
        if (emit_snapshots) std::cout << events.str() << '\n';
    }
    if (emit_snapshots) return;
    for (int test = 0; test < 11; ++test) {
        ControlPair pair;
        std::ostringstream events;
        InferenceGate gate({}, state, nullptr, &events, pair.fds[0]);
        require(!gate.admit_prepared() && state == -1, "empty pipe granted work");
        if (test == 0) {
            pair.send(frame(2, 1000));
            require(!gate.admit_prepared() && state == -1, "no initial pause");
            continue;
        }
        // Do not rely on operand evaluation order for publication timestamps.
        pair.send(frame(1, 0));
        pair.send(frame(2, 1000));
        if (test == 8) {
            pair.send(frame(3, 300));
            require(!gate.admit_prepared() && state == 0, "missing startup trim");
            require(gate.admit_prepared() && state == 300, "positive grant not coalesced");
            gate.finish(gate.begin_compute());
            gate.confirm_attempt();
            require(events.str().find("NRESUME1 3 ") != std::string::npos, "wrong applied sequence");
            continue;
        }
        require(!gate.admit_prepared() && state == 0, "missing initial pause");
        require(gate.admit_prepared() && state == 1000, "initial grant ignored");
        const auto now = steady_clock::now();
        const auto wake = gate.control_deadline(now + milliseconds(30));
        require(wake <= now + milliseconds(3) && gate.control_deadline(wake - milliseconds(1)) ==
                    wake - milliseconds(1), "job wait skipped a control poll or extended an earlier deadline");
        if (test >= 9) {
            const auto done = gate.finish(gate.begin_compute());
            if (test == 9) {
                pair.send(frame(3, 0));
                pair.send(frame(4, 600));
            } else {
                pair.close_end(pair.fds[1]);
            }
            gate.confirm_attempt(true);
            const auto log = events.str();
            const auto resume = log.find("NRESUME1 2 ");
            require(resume != std::string::npos, "lost completed callback");
            if (test == 10) {
                require(state == -1 && log.find("NPIPE1 CLOSED ", resume) != std::string::npos &&
                            !gate.admit_prepared(), "hit retained work after EOF");
                continue;
            }
            const auto hold = log.find("NDRAIN1 3 ", resume);
            const auto stamp = std::to_string(duration_cast<nanoseconds>(done.time_since_epoch()).count());
            require(state == 0 && hold != std::string::npos &&
                        log.find(" " + stamp + " ", hold) != std::string::npos,
                    "hit skipped the queued revocation or lost callback identity");
            std::atomic<std::uint64_t> tiles{61440};
            require(write_progress_sample(events, tiles, state) &&
                        events.str().find(" 61440 0\n", hold) != std::string::npos,
                    "wrong post-drain progress or duty");
            require(gate.admit_prepared() && state == 600 &&
                        events.str().find("NRESUME1 4 ") == std::string::npos,
                    "checking a hit consumed the next admission");
            continue;
        }
        gate.finish(gate.begin_compute());
        gate.confirm_attempt();
        require(gate.admit_prepared(), "fresh pipe heartbeat not retained");
        pair.send(frame(3, 250));
        pair.send(frame(4, 0));
        pair.send(frame(5, 550));
        require(!gate.admit_prepared() && state == 0 && events.str().find("NDRAIN1 4 ") != std::string::npos,
                "queued revocation skipped");
        require(gate.admit_prepared() && state == 550, "partial grant ignored");
        if (test == 1 || test == 2) {
            if (test == 2) pair.send(frame(6, 1000));
            pair.close_end(pair.fds[1]);
            require(!gate.admit_prepared() && state == -1, "grant survived EOF");
            const auto closed = events.str();
            require(closed.find("NPIPE1 CLOSED ") != std::string::npos &&
                    !gate.admit_prepared() && events.str() == closed, "missing or repeated pipe loss");
        } else if (test == 3) {
            std::this_thread::sleep_for(milliseconds(370));
            require(!gate.admit_prepared() && state == -1, "expired pipe grant");
            pair.send(frame(6, 1000));
            require(gate.admit_prepared(), "fresh grant failed after expiry");
        } else {
            if (test == 4) pair.send(frame(7, 1000));
            if (test == 5) pair.send("NIF1 malformed\n");
            if (test == 6) pair.send("NIF1 1 6 ");
            if (test == 7) pair.send(frame(6, 1000, -5000));
            require(!gate.admit_prepared() && state == -1, "damaged command retained grant");
            pair.send(frame(6, 1000));
            require(!gate.admit_prepared() && state == -1, "damaged pipe was reused");
        }
    }
}

void check_reclaim_expiry() {
    // The synchronous callback queues a fresh zero before returning. It
    // must not be consumed as a substitute for the expired trim.
    static ControlPair pair;
    static int calls = 0;
    static const auto hold = [](int seq, int age_ms = 0) {
        const auto now = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        return "NIF1 " + std::to_string(now - age_ms) + " " + std::to_string(seq) + " 0 1\n";
    };
    const auto slow = [] {
        if (++calls != 1) return;
        std::this_thread::sleep_for(milliseconds(380)); // exceeds the original 350 ms TTL
        pair.send(hold(2));
    };
    std::ostringstream events;
    std::atomic<int> state{-2};
    std::atomic<std::uint64_t> tiles{0};
    InferenceGate gate({}, state, slow, &events, pair.fds[0], &tiles, std::string(32, 'b'));
    pair.send(hold(1));
    require(!gate.admit_prepared() && calls == 1, "expected a single synchronous reclaim");
    require(events.str().empty() && state == -1, "expired trim acknowledged after reclaim");
    require(!gate.admit_prepared() && state == 0 && calls == 1, "queued hold lost or reclaimed twice");
    const auto line = events.str();
    require(line.rfind("NDRAIN2 2 ", 0) == 0 && line.find('\n') == line.size() - 1,
            "expected one ACK for the fresh hold only");
    require(!gate.admit_prepared() && events.str() == line && calls == 1, "duplicate ACK or reclaim");

    // Both records can also arrive in one read. Discarding the expired
    // record must preserve the newer one in the pipe's internal queue.
    ControlPair batch;
    std::ostringstream trace;
    std::atomic<int> batch_state{-2};
    static int batch_calls = 0;
    InferenceGate batched({}, batch_state, [] {
        ++batch_calls;
        std::this_thread::sleep_for(milliseconds(190));
    }, &trace, batch.fds[0]);
    const auto first = hold(1, 200);
    batch.send(first + hold(2));
    require(!batched.admit_prepared() && batch_state == -1 && trace.str().empty() && batch_calls == 1,
            "expired first record in burst acknowledged");
    require(!batched.admit_prepared() && batch_state == 0 && batch_calls == 1 &&
            trace.str().rfind("NDRAIN1 2 ", 0) == 0, "fresh tail of burst discarded");
}

void check_admission(const std::filesystem::path& path, bool report) {
    std::atomic<int> state{-2};
    std::ostringstream events;
    InferenceGate gate(path, state, nullptr, report ? &events : nullptr);
    auto publish = [&](int seq, int rate, int age_ms = 0) {
        std::ofstream out(path, std::ios::binary);
        out << "NIF1 " << duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count() - age_ms
            << ' ' << seq << ' ' << rate << " 0\n";
        out.close();
        require(bool(out), "test heartbeat write failed");
    };
    publish(1, 1000);
    require(gate.permitted(), "initial permit");
    // Deliberately skip the 3 ms poll interval. No callback followed this admission.
    publish(2, 0);
    require(!gate.admit_prepared() && state == 0, "positive grant cached after prepare");
    const auto first = events.str();
    if (report)
        require(first.rfind("NDRAIN1 2 ", 0) == 0 && first.find(" 0 0 0 ") != std::string::npos,
                "idle hold reported a launch");
    require(!gate.admit_prepared() && events.str() == first, "repeated idle ACK");
    publish(3, 0, 400);
    require(!gate.admit_prepared() && state == -1 && events.str() == first, "stale hold ACK");
    publish(4, 1001);
    require(!gate.admit_prepared() && state == -1 && events.str() == first, "invalid permit ACK");
    std::filesystem::remove(path);
    require(!gate.admit_prepared() && state == -1 && events.str() == first, "lost signal ACK");
    publish(5, 1000);
    require(gate.admit_prepared(), "fresh permit ignored");
    publish(6, 1000);
    require(gate.admit_prepared() && events.str() == first, "grant counted as completed work");
    gate.finish(gate.begin_compute());
    gate.confirm_attempt();
    const auto resumed = events.str();
    if (report)
        require(resumed.find("NRESUME1 5 ") == first.size(), "heartbeat replaced first resume sequence");
    else
        require(resumed.empty(), "unexpected telemetry");
    require(gate.admit_prepared(), "repeat permit");
    gate.finish(gate.begin_compute());
    gate.confirm_attempt();
    require(events.str() == resumed, "duplicate resume event");
    std::filesystem::remove(path);
    require(!gate.admit_prepared() && state == -1, "deleted permit survived final admission");
    publish(7, 250);
    require(gate.admit_prepared() && state == 250, "fresh partial grant ignored");
    publish(8, 1001);
    require(!gate.admit_prepared() && state == -1, "malformed grant left a partial permit active");
    std::filesystem::remove(path);
}

void check_hold_trim_episode(const std::filesystem::path& path) {
    // A HOLD can arrive during preparation; final admission must re-read it.
    // TRIM adds one reclaim per episode, and a fresh grant re-arms it.
    std::atomic<int> state{-2};
    // A lost frame can also deny admission and invoke reclaim. Require
    // the requested duty to distinguish a valid pause from that failure.
    const int before = trims;
    InferenceGate gate(path, state, release);
    const auto publish = [&](int seq, int rate, bool trim) {
        std::ofstream out(path, std::ios::binary);
        out << "NIF1 " << duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count()
            << ' ' << seq << ' ' << rate << ' ' << (trim ? 1 : 0) << '\n';
        out.close();
        require(bool(out), "test heartbeat write failed");
    };
    publish(1, 1000, false);
    require(gate.permitted() && state == 1000, "initial permit");
    publish(2, 0, false);
    require(!gate.admit_prepared() && state == 0, "HOLD did not establish a valid pause after preparation");
    require(trims == before, "warm HOLD reclaimed");
    require(!gate.admit_prepared() && state == 0, "repeated HOLD did not establish a valid pause");
    require(trims == before, "repeated HOLD reclaimed");
    publish(3, 0, true);
    require(!gate.admit_prepared() && state == 0, "TRIM did not establish a valid pause");
    require(trims == before + 1, "TRIM did not reclaim once");
    publish(4, 0, true);
    require(!gate.admit_prepared() && state == 0, "repeated TRIM did not establish a valid pause");
    require(trims == before + 1, "repeated TRIM reclaimed again");
    publish(5, 1000, false);
    require(gate.admit_prepared() && state == 1000, "fresh permit did not admit");
    require(trims == before + 1, "fresh permit reclaimed");
    publish(6, 0, false);
    require(!gate.admit_prepared() && state == 0, "new HOLD did not establish a valid pause");
    require(trims == before + 1, "new HOLD reclaimed before TRIM");
    publish(7, 0, true);
    require(!gate.admit_prepared() && state == 0, "new TRIM did not establish a valid pause");
    require(trims == before + 2, "new episode did not reclaim once");
    publish(8, 1000, false);
    require(gate.admit_prepared() && state == 1000, "new episode fresh permit did not admit");
    require(trims == before + 2, "new episode fresh permit reclaimed");
    std::filesystem::remove(path);
}

void check_duty_timer() {
    const auto start = steady_clock::time_point{} + seconds(30);
    DutyTimer timer;
    // A 9 ms launch at 9 per mille leaves 991 ms to wait. After 250 ms,
    // 741 ms remain, then 351 ms at 19. After another 61 ms, 290 ms
    // remain, which becomes 190 ms at 29.
    timer.finish(start, milliseconds(9), 9);
    require(timer.next() == start + milliseconds(991), "initial partial duty");
    timer.update(start + milliseconds(250), 19);
    require(timer.next() == start + milliseconds(601), "9 to 19 repaid elapsed time");
    timer.update(start + milliseconds(290), 19);
    require(timer.next() == start + milliseconds(601), "unchanged duty moved deadline");
    timer.update(start + milliseconds(311), 29);
    require(timer.next() == start + milliseconds(501), "19 to 29 lost remaining wait");
    timer.update(start + milliseconds(401), 10);
    require(timer.next() == start + milliseconds(691), "lower duty did not extend remaining wait");

    timer.update(start + milliseconds(411), 0);
    require(timer.next() == start + milliseconds(691), "pause cleared pending wait");
    timer.update(start + milliseconds(451), -1);
    require(timer.next() == start + milliseconds(691), "lost signal moved deadline");
    timer.update(start + milliseconds(491), 20);
    require(timer.next() == start + milliseconds(591), "resume lost prior partial duty");
    timer.update(start + milliseconds(501), 0);
    const auto resumed = start + seconds(2);
    timer.update(resumed, 100);
    require(timer.next() <= resumed, "expired hold imposed a new delay");
    timer.finish(resumed + milliseconds(2), milliseconds(2), 100);
    require(timer.next() == resumed + milliseconds(20), "idle time bought a burst on resume");
    timer.update(resumed + milliseconds(3), 1000);
    require(timer.next() == resumed + milliseconds(3), "full duty kept a partial wait");

    const auto edge = resumed + seconds(1);
    timer.finish(edge, milliseconds(40), 100);
    require(timer.next() == edge + milliseconds(360), "slow arithmetic was undercharged");
    timer.finish(edge, seconds(2), 1);
    require(timer.next() == edge + seconds(1998), "slow arithmetic at minimum duty");
    timer.update(edge + milliseconds(1), 1000);
    require(timer.next() == edge + milliseconds(1), "full grant must cancel even a long wait");
    timer.finish(edge, microseconds(999), 999);
    require(timer.next() == edge + microseconds(1), "highest partial duty lost its wait");
    const auto tick = steady_clock::duration{1};
    timer.finish(edge, tick, 500);
    timer.update(edge, 900);
    require(timer.next() == edge + tick, "fractional remaining tick rounded down");
    for (const int rate : {-1, 0, 1000}) {
        timer.finish(edge, milliseconds(1), 100);
        timer.finish(edge, milliseconds(5), rate);
        require(timer.next() == edge, "nonpartial finish retained a wait");
    }
}
}
int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--drain-trace") {
        check_pipe(true);
        return 0;
    }
    check_duty_timer();
    Heartbeat parser;
    for (const auto* invalid : {"", "NIF1 ", "NIF1 1 1 999 0", "NIF1 1 1 99 0\nbad",
                                "NIF1 7 1 1 0\n", "NIF1 1 1 2000 0\n", "NIF1 1 1 -1 0\n",
                                "NIF1 1 1 20 1\n", "NIF1 1 1 1 0\r\n", "NIF1 1 1 0 2\n"}) {
        const auto g = parser.accept(invalid, 5, 0);
        require(g.permille < 0 && g.release, "malformed frame did not fail closed");
    }
    const auto full = "NIF1 1000 9 1000 0\n";
    require(parser.accept(full, 1020, 100).permille == 1000, "fresh frame");
    require(parser.accept(full, 1349, 429).permille == 1000, "permit expired early");
    require(parser.accept(full, 1300, 430).permille < 0, "same timestamp renewed");
    require(parser.accept("NIF1 1250 9 400 0\n", 1300, 500).permille < 0, "mutated generation");
    require(parser.accept("NIF1 1200 1 1000 0\n", 1300, 500).permille < 0, "old writer");
    require(parser.accept("NIF1 1300 1 0 1\n", 1300, 510).permille == 0, "paused restart");
    require(parser.accept("NIF1 1300 2 402 0\n", 1300, 510).permille == 402, "adaptive permit");
    require(parser.accept("NIF1 1300 2 402 0\n", 1650, 512).permille < 0, "wall expiry");
    require(parser.accept("NIF1 1300 2 402 0\n", 1305, 513).permille < 0, "expired grant revived");
    require(parser.accept("NIF1 1301 3 999 0\n", 1700, 514).permille < 0, "late grant");
    require(parser.accept("NIF1 1301 3 999 0\n", 1400, 515).permille < 0, "late grant revived");
    require(parser.accept("NIF1 1401 4 200 0\n", 1402, 516).permille == 200, "fresh grant rejected");
    require(parser.accept("NIF1 1401 4 200 0\n", 1400, 517).permille < 0, "clock moved backwards");
    require(parser.accept("NIF1 1401 4 200 0\n", 1402, 518).permille < 0, "future grant revived");
    const auto path = std::filesystem::temp_directory_path() /
        ("neuro-nif-" + std::to_string(steady_clock::now().time_since_epoch().count()));
    auto write = [&](int generation, int rate, bool drop) {
        std::ofstream out(path, std::ios::binary);
        out << "NIF1 " << duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count()
            << ' ' << generation << ' ' << rate << ' ' << drop << '\n';
        out.close();
        require(bool(out), "write");
        std::this_thread::sleep_for(milliseconds(8));
    };
    set_compute_release_hook(release);
    std::atomic<int> state{-2};
    std::atomic<bool> stop{false};
    InferenceGate resident(path, state);
    require(!resident.permitted() && state == -1 && trims == 0, "resident startup");
    write(1, 1000, false);
    require(resident.permitted(), "resident grant");
    write(2, 0, true);
    require(!resident.permitted() && trims == 0, "ordinary pause freed resident buffers");
    suspend_compute(false);
    resume_compute();
    std::filesystem::remove(path);
    std::this_thread::sleep_for(milliseconds(6));
    require(!resident.permitted() && trims == 0, "lost signal freed resident buffers");

    InferenceGate gate(path, state, release);
    require(!gate.permitted() && state == -1 && trims == 1, "startup");
    write(1, 1000, false);
    require(gate.permitted() && state == 1000, "idle");
    write(2, 0, false);
    require(!gate.permitted() && state == 0 && trims == 1, "warm hold");
    write(3, 0, true);
    require(!gate.permitted() && trims == 2, "cold hold");
    suspend_compute();
    write(4, 100, false);
    require(gate.permitted() && state == 100 && compute_suspended(), "manual pause erased");
    resume_compute();
    require(gate.wait(stop), "resume");
    const auto compute_start = steady_clock::now();
    std::this_thread::sleep_for(milliseconds(2));
    gate.finish(compute_start);
    const auto before = steady_clock::now();
    require(gate.wait(stop) && steady_clock::now() - before > milliseconds(5), "unpaced");
    std::filesystem::remove(path);
    std::this_thread::sleep_for(milliseconds(6));
    require(!gate.permitted() && state == -1 && trims == 4, "signal loss");
    std::thread stopper([&] { std::this_thread::sleep_for(milliseconds(10)); stop.store(true); });
    const auto admitted = gate.wait(stop);
    stopper.join();
    require(!admitted, "stuck during exit");
    set_compute_release_hook(nullptr);
    check_admission(path, false);
    check_admission(path, true);
    check_pipe();
    check_reclaim_expiry();
    check_hold_trim_episode(path);
    std::cout << "inference gate ok\n";
}
