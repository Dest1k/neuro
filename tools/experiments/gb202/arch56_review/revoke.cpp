// SPDX-License-Identifier: MIT
// ARCH56. Exercise the unmodified host coordinator, with a CPU-only mock scan.
#include "neuro/mining_job.hpp"
#include "fixtures/pearl_golden.hpp"
#include "fixtures/proof_golden.hpp"

#include <iostream>
#include <stdexcept>
#include <vector>

using namespace neuro;
using namespace neuro::host;

static void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

int main() {
    const auto& fixture = pearl_golden::fixtures[1];
    Job job;
    job.job_id = "offline-arch56";
    job.header = fixture.header;
    job.target = proof_golden::pool_target_be;
    job.cert_version = fixture.cert_version;
    job.shape = fixture.shape;
    job.connection = 1;
    const auto seed = pearl_golden::fixed_seed;
    for (bool winner : {false, true}) {
        Coordinator coordinator;
        const auto ticket = coordinator.publish(job);
        bool demand = false;
        int replay_calls = 0;
        int after_revoke = 0;
        int prepared = 0;
        const auto replay = [&](const fullk::Input&) {
            ++replay_calls;
            return fullk::Result{};
        };
        const auto result = coordinator.run_batch(ticket, seed, 0, 2,
            [&](std::uint32_t count, const NextPanel& next) {
                check(count == 2 && next(), "missing first input");
                ++prepared;
                demand = true;
                if (next()) ++prepared;
                return std::vector<int>{winner ? 0 : -1};
            }, replay, [&] {
                if (demand) ++after_revoke;
                return !demand;
            });
        check(prepared == 1 && result.size() == 2, "unexpected supply");
        check(result[1].status == Status::cancelled, "second panel not cancelled");
        check(result[0].status == (winner ? Status::cancelled : Status::miss),
              "unexpected first outcome");
        check(replay_calls == 0 && after_revoke >= (winner ? 2 : 1), "missing revocation check");
        const auto retry = coordinator.run_attempt(ticket, seed, 1, replay);
        check(retry.status == Status::error && retry.error.find("consecutive") != std::string::npos,
              "unissued index reused");
        demand = false;
        const auto resumed = coordinator.run_batch(ticket, seed, 2, 1,
            [](std::uint32_t count, const NextPanel& next) {
                check(count == 1 && next(), "missing resumed input");
                return std::vector<int>{-1};
            }, replay, [&] { return !demand; });
        check(resumed.size() == 1 && resumed.front().status == Status::miss &&
              !replay_calls, "unexpected resume");
        std::cout << (winner ? "hit" : "miss") << " panels=" << prepared
                  << " first=" << status_name(result[0].status)
                  << " second=" << status_name(result[1].status)
                  << " checks_after_revoke=" << after_revoke << " replay=" << replay_calls
                  << " index_1_rejected next=2\n";
    }
}
