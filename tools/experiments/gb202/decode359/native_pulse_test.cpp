// SPDX-License-Identifier: MIT
// Linux CPU only. From the repository root, build this file together with
// native/host/inference_gate.cpp using -std=c++17 -pthread -Inative/include
// -DNEURO_DECODE_ONCE=1. Each case gets its own worker process.
//
// The experiment requires one synchronous controlled worker per GPU with
// --inference-pipe --progress --drain-events --drain-tiles ID --stop-file FILE.
// Never use --batch or standalone.
// Validate the argv and exact build independently: an uncontrolled CLI mode
// does not instantiate the gate. First send HOLD and wait for its drain ACK
// and NPREP1 (CPU data ready, no evidence of a warm GPU or active decode).
// Then send one NIF1 duty=1 and explicitly revoke it. An omitted or unobserved
// result never justifies a retry. The process latch cannot survive exec.
//
// NIF1 uses local wall time before receipt. A clock step before the read can
// distort age. The monotonic cutoff limits entry after receipt, not the
// duration of an admitted call, preemption, GPU overlap, or effective duty.
// A context created on that call may be cold. The host cannot preempt CUDA.
// These tests do not establish an independent end-of-work bound for probe359.
#include "neuro/inference_gate.hpp"

#include <chrono>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>

#if !defined(NEURO_DECODE_ONCE) || NEURO_DECODE_ONCE != 1
#error "compile the gate and this test with -DNEURO_DECODE_ONCE=1"
#endif

using namespace std::chrono;
using neuro::host::InferenceGate;

namespace {
void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

int trims = 0;
void trim() { ++trims; }

struct TestPipe {
    int fd[2];
    std::ostringstream events;
    std::atomic<int> state{-1};
    std::atomic<std::uint64_t> tiles{0};
    TestPipe() { check(::pipe(fd) == 0, "pipe"); }
    ~TestPipe() {
        ::close(fd[0]);
        if (fd[1] >= 0) ::close(fd[1]);
    }

    void put(const std::string& data) {
        check(::write(fd[1], data.data(), data.size()) == ssize_t(data.size()), "write");
    }
    void close_writer() {
        check(::close(fd[1]) == 0, "close");
        fd[1] = -1;
    }
    std::string frame(int seq, int rate, bool drop = false) {
        const auto ms = duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
        return "NIF1 " + std::to_string(ms) + " " + std::to_string(seq)
             + " " + std::to_string(rate) + (drop ? " 1\n" : " 0\n");
    }
    bool has(const std::string& text) const { return events.str().find(text) != std::string::npos; }
    void initial(InferenceGate& gate) {
        put(frame(1, 0, true));
        check(!gate.admit_prepared() && state == 0 && has("NDRAIN2 1 "), "initial HOLD");
        check(!gate.warm_hold() && !gate.signal_prepared(), "prepared on trim");
        put(frame(2, 0));
    }
    void ready(InferenceGate& gate) {
        initial(gate);
        check(gate.warm_hold() && has("NDRAIN2 2 "), "no warm ACK");
        check(gate.signal_prepared() && has("NPREP1 2 "), "no CPU ready event");
        const auto text = events.str();
        std::istringstream payload(text.substr(text.find("NPREP1 2 ") + 9));
        std::int64_t timestamp;
        std::string generation, extra;
        check((payload >> timestamp >> generation) && !(payload >> extra)
              && timestamp > 0 && generation == std::string(32, 'a'), "bad NPREP1");
        check(!gate.signal_prepared() && events.str() == text, "repeated NPREP1");
    }
};

struct Worker : TestPipe {
    InferenceGate gate{{}, state, trim, &events, fd[0], &tiles, std::string(32, 'a')};
};

void success(bool proof) {
    Worker w;
    if (proof) w.gate.enable_proof_service();
    w.initial(w.gate);
    check(w.gate.signal_prepared(), "prepare before wait");
    w.put(w.frame(3, 1));
    std::atomic<bool> stop{false};
    check(w.gate.wait(stop) && w.gate.permitted() && w.gate.admit_prepared(), "fresh pulse");
    const auto start = w.gate.begin_compute();
    w.gate.finish(start);
    if (proof) {
        w.put(w.frame(4, 0) + w.frame(5, 0, true));
        w.gate.service_proof();
        check(!w.has("NDRAIN2 4 ") && !w.has("NRESUME1"), "premature proof ACK");
    }
    w.gate.confirm_attempt();
    check(w.has("NRESUME1 3 "), "missing completion");
    w.tiles = 128;
    if (!proof) {
        check(!w.gate.permitted() && !w.gate.admit_prepared(), "cached grant reused");
        w.put(w.frame(4, 0) + w.frame(5, 0, true));
        check(!w.gate.admit_prepared(), "HOLD allowed work");
    }
    check(!w.gate.admit_prepared() && trims == 2, "trim after pulse");
    check(w.has("NDRAIN2 4 ") && w.has("NDRAIN2 5 ") && w.has(" 128 aaaa"), "drain proof");
    w.put(w.frame(6, 1));
    check(!w.gate.admit_prepared() && !w.has("NDRAIN2 6 "), "second pulse or fake ACK");
    w.put(w.frame(7, 1000) + w.frame(8, 0));
    check(!w.gate.admit_prepared() && w.has("NDRAIN2 8 "), "post-attempt control");
    Worker replacement;
    replacement.initial(replacement.gate);
    check(!replacement.gate.signal_prepared(), "reopened process latch");
    replacement.put(replacement.frame(3, 1));
    check(!replacement.gate.admit_prepared(), "gate reconstruction reset process latch");
    w.put(w.frame(9, 1));
    std::thread stopper([&] { std::this_thread::sleep_for(milliseconds(10)); stop = true; });
    const bool again = w.gate.wait(stop);
    stopper.join();
    check(!again && stop, "wait allowed another attempt or ignored stop");
}

void run(int id) {
    if (id == 0 || id == 1) return success(id == 1);
    Worker w;
    if (id == 2) {
        for (int missing : {0, 1, 2}) {
            bool rejected = false;
            try {
                InferenceGate invalid({}, w.state, trim, missing == 0 ? nullptr : &w.events,
                                      missing == 1 ? -1 : w.fd[0],
                                      missing == 2 ? nullptr : &w.tiles,
                                      missing == 2 ? "" : std::string(32, 'a'));
            } catch (const std::invalid_argument&) { rejected = true; }
            check(rejected, "allowed missing pipe or event log");
        }
        return;
    }
    if (id == 3) {
        w.put(w.frame(1, 0, true) + w.frame(2, 1));
        check(!w.gate.admit_prepared() && !w.gate.admit_prepared(), "grant before ACK");
        return;
    }
    if (id == 15) {
        w.initial(w.gate);
        check(w.gate.warm_hold(), "missing warm ACK");
        w.put(w.frame(3, 1));
        check(!w.gate.signal_prepared() && !w.gate.admit_prepared() && !w.has("NPREP1"),
              "grant preceding CPU preparation");
        return;
    }
    if (id == 18) {
        w.initial(w.gate);
        check(w.gate.warm_hold(), "missing warm ACK");
        w.events.setstate(std::ios::badbit);
        bool rejected = false;
        try { w.gate.signal_prepared(); } catch (const std::runtime_error&) { rejected = true; }
        w.events.clear();
        w.put(w.frame(3, 1));
        check(rejected && !w.gate.admit_prepared(), "admitted on failed NPREP1 publication");
        return;
    }
    w.ready(w.gate);
    if (id == 19) {
        // A fresh HOLD after losing continuity cannot rearm a prepared panel.
        std::this_thread::sleep_for(milliseconds(370));
        w.put(w.frame(3, 0));
        check(!w.gate.admit_prepared() && w.has("NDRAIN2 3 "), "renewed HOLD not served");
        w.put(w.frame(4, 1));
        check(!w.gate.admit_prepared(), "expired control reopened");
        return;
    }
    if (id == 16 || id == 17) {
        w.put(w.frame(3, 0, id == 16));
        check(!w.gate.admit_prepared() && w.has("NDRAIN2 3 "), "intervening HOLD");
        w.put(w.frame(4, 1));
        check(w.gate.admit_prepared() == (id == 17), "invalid continuity after NPREP1");
        return;
    }
    if (id == 4 || id == 5) {
        w.put(w.frame(3, id == 4 ? 2 : 1000));
        check(!w.gate.admit_prepared() && !w.has("NDRAIN2 3 "), "wrong rate");
        w.put(w.frame(4, 1));
        check(!w.gate.admit_prepared(), "renewal after invalid grant");
        return;
    }
    if (id == 6) {
        w.put(w.frame(3, 1) + w.frame(4, 1));
        check(!w.gate.admit_prepared(), "coalesced grants");
        return;
    }
    if (id == 7) {
        // Keep the embedded stamp ordered, but delay the first read.
        w.put(w.frame(3, 1));
        std::this_thread::sleep_for(milliseconds(9));
        check(!w.gate.admit_prepared(), "late first observation");
        return;
    }
    w.put(w.frame(3, 1));
    check(w.gate.permitted(), "preparation denied");
    if (id == 8) std::this_thread::sleep_for(milliseconds(9));
    if (id == 9) w.put(w.frame(4, 0));
    if (id == 10) w.close_writer();
    if (id <= 10) {
        check(!w.gate.admit_prepared(), "missed expiry, HOLD or writer loss in preparation");
        if (id == 9) check(w.has("NDRAIN2 4 "), "lost revocation ACK");
        if (id == 10) check(w.has("NPIPE1 CLOSED "), "lost EOF evidence");
        return;
    }
    check(w.gate.admit_prepared(), "no final admission");
    if (id == 11) {
        // Coordinator invalidated the ticket between admission and compute.
        w.put(w.frame(4, 1));
        check(!w.gate.admit_prepared() && !w.has("NRESUME1"), "cancelled pulse reused");
        return;
    }
    if (id == 12) std::this_thread::sleep_for(milliseconds(9));
    if (id == 13) w.close_writer();
    if (id == 14) w.put(w.frame(4, 0));
    bool failed = false;
    try { w.gate.begin_compute(); } catch (const neuro::host::PulseCancelled&) { failed = true; }
    check(failed && w.state < 0 && !w.has("NRESUME1"), "late callback entered");
    w.gate.confirm_attempt();
    check(!w.gate.admit_prepared() && !w.has("NRESUME1"), "revoked pulse rearmed");
    if (id == 14) check(w.has("NDRAIN2 4 "), "lost post-admission HOLD");
}
} // namespace

int main() {
    for (int id = 0; id <= 19; ++id) {
        const auto pid = ::fork();
        check(pid >= 0, "fork");
        if (!pid) {
            ::alarm(3);
            try { run(id); }
            catch (const std::exception& e) {
                std::cerr << "case " << id << ": " << e.what() << '\n';
                ::_exit(1);
            }
            ::_exit(0);
        }
        int status = 0;
        if (::waitpid(pid, &status, 0) != pid || !WIFEXITED(status) || WEXITSTATUS(status))
            return 1;
    }
    std::cout << "20 CPU decode pulse cases passed\n";
}
