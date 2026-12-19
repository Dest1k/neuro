// SPDX-License-Identifier: MIT
// Full controlled-engine cycle with an empty miss callback and FORCESTAMP73=0/1.
#include "fixture.hpp"
#include <poll.h>
#include <unistd.h>

namespace {
using Clock = std::chrono::steady_clock;
using I = std::int64_t;
constexpr char scope[] = "PIPECYCLE23-closed";

I stamp() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
}
void check(bool condition, const char* message) {
    if (!condition) {
        std::cerr << "FAIL " << message << std::endl;
        std::_Exit(2);
    }
}
template<class F> void until(F predicate, const char* message) {
    const auto deadline = Clock::now() + std::chrono::seconds(20);
    while (!predicate() && Clock::now() < deadline)
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    check(predicate(), message);
}

struct Trial {
    int tap[2]{-1, -1}, ack[2]{-1, -1};
    std::atomic<bool> stop{false};
    std::atomic<int> calls{0};
    std::string generation = "0123456789abcdef0123456789abcdef";
    EngineStats stats;
    ScriptPool pool;
    std::vector<std::uint32_t> indices;
    std::ostringstream events;
    ~Trial() {
        for (int fd : tap) if (fd >= 0) ::close(fd);
        for (int fd : ack) if (fd >= 0) ::close(fd);
    }
    std::string frame(int seq, int duty, bool trim) const {
        const auto wall = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        return "NIF1 " + std::to_string(wall) + " " + std::to_string(seq) + " " +
               std::to_string(duty) + (trim ? " 1\n" : " 0\n");
    }
    void send(int seq, int duty, bool trim = false) {
        const auto line = frame(seq, duty, trim);
        check(::write(tap[1], line.data(), line.size()) == ssize_t(line.size()), "control write");
    }
    void receive_ack(int seq, std::string& line) {
        pollfd input{ack[0], POLLIN, 0};
        check(::poll(&input, 1, 15000) == 1 && (input.revents & POLLIN), "missing ACK");
        char data[512];
        const auto size = ::read(ack[0], data, sizeof data);
        check(size > 0 && data[size - 1] == '\n', "incomplete ACK");
        line.assign(data, static_cast<std::size_t>(size));
        check(line.find('\n') == line.size() - 1 &&
              line.rfind("NDRAIN2 " + std::to_string(seq) + " ", 0) == 0, "wrong ACK");
    }
};

struct Capture final : std::stringbuf {
    explicit Capture(Trial* value) : owner(value) {}
    Trial* owner;
    int sync() override {
        const auto line = str();
        owner->events << line;
        if (line.rfind("NDRAIN2 ", 0) == 0)
            check(::write(owner->ack[1], line.data(), line.size()) == ssize_t(line.size()), "ACK pipe");
        str("");
        return 0;
    }
};

void exercise(const fs::path& root) {
    if (!fs::exists(root)) fs::create_directories(root);
    check(fs::is_directory(root) && fs::is_empty(root), "experiment directory is not empty");
    Trial t;
    check(::pipe(t.tap) == 0 && ::pipe(t.ack) == 0, "fixture pipes");
    const auto job = notify("cycle", miss_target());
    Coordinator coordinator;
    MinerLedger ledger(root / "ledger.bin", scope);
    Capture capture{&t};
    std::ostream output(&capture);
    InferenceGate gate({}, t.stats.inference_duty, nullptr, &output, t.tap[0], &t.stats.tiles, t.generation);
    auto opt = options();
    opt.gate = &gate;
    opt.defer_a_noise = opt.reserve_group = true;
    opt.max_attempts = 1128;
    opt.result_queue_cap = 1;
    opt.shape = {1536, 5120};
    opt.proof_worker = false;
    I begin = 0, end = 0;
    const Compute compute = [&](const neuro::fullk::Input& input) {
        const int number = t.calls++;
        if (number == 127) begin = stamp();
        if (number == 1127) end = stamp();
        t.indices.push_back(input.signal_attempt);
        check(number < opt.max_attempts, "too many compute calls");
        neuro::fullk::Result result;
        result.jackpot_evaluated = true;
        result.jackpot_hit = false;
        return result;
    };
    t.send(1, 0, true);
    std::thread engine([&] { run_miner(coordinator, ledger, t.pool, compute, opt, t.stop, t.stats); });
    std::string line;
    t.receive_ack(1, line);
    t.pool.push(job);
    until([&] { return t.stats.jobs == 1; }, "initial job");
    t.send(2, 1000);
    until([&] { return t.calls == opt.max_attempts && t.stats.attempts == opt.max_attempts; },
          "measured attempts");
    t.stop = true;
    t.pool.wake_receive();
    engine.join();
    const auto elapsed = end - begin;
    check(begin > 0 && end >= begin, "invalid compute interval");

    check(t.indices.size() == 1128 && t.stats.attempts == 1128 && t.stats.misses == 1128 &&
          t.stats.cancelled == 0 && !t.stats.fatal && !t.stats.errors && ledger.healthy(),
          "engine settlement");
    for (std::size_t i = 0; i < t.indices.size(); ++i) check(t.indices[i] == i % 64, "attempt index");
    check(t.stats.tiles == 1128ull * neuro::fullk::tile_count(opt.shape), "tile accounting");
    t.send(3, 0, true);
    check(!gate.admit_prepared() && t.stats.inference_duty == 0, "HOLD admission");
    t.receive_ack(3, line);
    t.send(4, 1000);
    check(gate.admit_prepared() && t.stats.inference_duty == 1000, "fresh GRANT");
    const auto started = gate.begin_compute();
    gate.finish(started);
    gate.confirm_attempt(false);
    check(t.events.str().find("NRESUME1 4 ") != std::string::npos, "resume event");
    check(t.events.str().find("NDRAIN2 3 ") != std::string::npos, "HOLD ACK");
    ::close(t.tap[1]);
    t.tap[1] = -1;
    check(!gate.admit_prepared() && t.stats.inference_duty == -1, "channel close");
    check(t.events.str().find("NPIPE1 CLOSED ") != std::string::npos, "close event");

    const auto copy = root / "reopened.bin";
    check(fs::copy_file(root / "ledger.bin", copy), "copy ledger");
    MinerLedger reopened(copy, scope);
    auto parsed = parse_message(job).job;
    parsed.shape = opt.shape;
    parsed.connection = 1;
    const auto plan = reopened.claim(parsed, true, false);
    check(plan.series == 18 && plan.index == 40 && reopened.healthy() &&
          reopened.report_json().find("\"uncertain\":0") != std::string::npos,
          "reopened prefix");
    std::ofstream out(root / "result.json");
    out << "{\"schema\":\"neuro.pipecycle23.result.v1\",\"variant\":" << NEURO_FORCESTAMP73
        << ",\"elapsed_ns\":" << elapsed << ",\"attempts\":" << t.stats.attempts
        << ",\"cancelled\":" << t.stats.cancelled << ",\"next_index\":" << plan.index
        << ",\"hold_ack\":true,\"resume\":true,\"close_revoked\":true}\n";
}
} // namespace

int main(int argc, char** argv) {
    alarm(60);
    check(argc == 2, "usage: pipecycle23_probe DIR");
    exercise(argv[1]);
    return 0;
}
