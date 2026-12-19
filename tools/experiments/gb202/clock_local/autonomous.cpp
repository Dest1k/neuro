// SPDX-License-Identifier: MIT
// Autonomous local-trial admission with an independent observer timeline.
#define main witness_ipc_reference_main
#include "witness_ipc.cpp"
#undef main

namespace {
void restart_and_close(const fs::path& root) {
    Witness external{identity(7)};
    {
        const auto child = launch(root / "client.journal", identity(7), external, Scenario::drop_ack);
        echeck(child.rc == 4);
        echeck(external.phase == Phase::consumed && external.effects == 0);
    }
    const auto copy = root / "restart.journal";
    fs::copy_file(root / "client.journal", copy);
    const auto before = external;
    {
        const auto child = launch(copy, identity(7), external, Scenario::success, true);
        echeck(child.rc == 2);
        echeck(external.issue_requests == before.issue_requests);
        echeck(external.consume_requests == before.consume_requests + 1);
        echeck(external.denied_consume == before.denied_consume + 1);
        echeck(external.denied_phase_only == before.denied_phase_only + 1);
        echeck(external.effects == 0);
    }
    {
        const auto child = launch(copy, identity(8), external, Scenario::success);
        echeck(child.rc == 2);
        echeck(external.effects == 0);
    }
    external.phase = Phase::closed;
    {
        const auto child = launch(copy, identity(8), external, Scenario::success);
        echeck(child.rc == 0);
        echeck(external.phase == Phase::acked && external.effects == 1);
    }
    {
        const auto child = launch(copy, identity(8), external, Scenario::success);
        echeck(child.rc == 2);
        echeck(external.effects == 1);
    }
}

void snapshot_before_action(const fs::path& root) {
    Witness external{identity(9)};
    const auto journal = root / "snapshot.journal";
    {
        const auto child = launch(journal, identity(9), external, Scenario::drop_request);
        echeck(child.rc == 4);
        echeck(external.phase == Phase::issued && external.effects == 0);
    }
    const auto copy = root / "snapshot-copy.journal";
    fs::copy_file(journal, copy);
    external.expected.continuity = 6;
    const auto before = external;
    {
        const auto child = launch(copy, identity(9), external, Scenario::success, true);
        echeck(child.rc == 2);
        echeck(external.issue_requests == before.issue_requests);
        echeck(external.denied_consume == before.denied_consume + 1);
        echeck(external.denied_phase_only == before.denied_phase_only);
        echeck(external.effects == 0);
    }
    external.phase = Phase::closed;
    auto rebound = identity(10);
    rebound.continuity = 7;
    external.expected = rebound;
    {
        const auto child = launch(copy, rebound, external, Scenario::success);
        echeck(child.rc == 0);
        echeck(external.phase == Phase::acked && external.effects == 1);
    }
}

void suspend(const fs::path& root) {
    Witness external{identity(11)};
    const auto journal = root / "suspend.journal";
    {
        const auto child = launch(journal, identity(11), external, Scenario::drop_request);
        echeck(child.rc == 4);
    }
    {
        const auto child = launch(journal, identity(11), external, Scenario::success, true, 155000);
        echeck(child.rc == 2);
        echeck(external.effects == 0 && external.phase == Phase::issued && external.denied_consume == 1);
    }
}

void loss_and_restart(const fs::path& root) {
    Witness external{identity(12)};
    {
        const auto child = launch(root / "loss.journal", identity(12), external, Scenario::loss);
        echeck(child.rc == 4);
        echeck(!external.healthy && external.effects == 0);
    }
    const auto before = external;
    {
        const auto child = launch(root / "loss.journal", identity(13), external, Scenario::success);
        echeck(child.rc == 2);
        echeck(external.effects == before.effects && external.latest == 12);
    }
}

void independent_timeline(const fs::path& root) {
    Witness external{identity(14)};
    const auto journal = root / "timeline.journal";
    {
        const auto child = launch(journal, identity(14), external, Scenario::drop_request);
        echeck(child.rc == 4);
        echeck(external.phase == Phase::issued);
    }
    // Two alternative continuations from the same issued state. Neither
    // observer travels backwards. The client always claims 14,999 ms.
    {
        auto expired = external;
        const auto child = launch(journal, identity(14), expired, Scenario::success, true,
                                  expired.issued_at + 14999, expired.issued_at + 15000);
        echeck(child.rc == 2);
        echeck(expired.denied_consume == 1 && expired.phase == Phase::issued);
        echeck(expired.effects == 0);
    }
    const auto observer_now = external.issued_at + 14999;
    {
        const auto child = launch(journal, identity(14), external, Scenario::success, true,
                                  observer_now, observer_now);
        echeck(child.rc == 0);
        echeck(external.phase == Phase::acked && external.effects == 1);
    }
}

void revoke_before_ack(const fs::path& root) {
    Witness external{identity(15)};
    {
        const auto child = launch(root / "revoke.journal", identity(15), external, Scenario::revoke);
        echeck(child.rc == 2);
        echeck(external.phase == Phase::closed && external.effects == 1);
    }
    {
        const auto child = launch(root / "revoke.journal", identity(16), external, Scenario::success);
        echeck(child.rc == 0);
        echeck(external.phase == Phase::acked && external.effects == 2);
    }
}
} // namespace

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    alarm(20);
    const auto root = fs::path(argv[1]) /
        ("autonomous-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         "-" + std::to_string(::getpid()));
    for (const auto* name : {"restart", "snapshot", "suspend", "loss", "timeline", "revoke"})
        fs::create_directories(root / name);
    restart_and_close(root / "restart");
    snapshot_before_action(root / "snapshot");
    suspend(root / "suspend");
    loss_and_restart(root / "loss");
    independent_timeline(root / "timeline");
    revoke_before_ack(root / "revoke");
    std::cout << "PASS " << checks << " autonomous admission checks, no live admission\n";
}
