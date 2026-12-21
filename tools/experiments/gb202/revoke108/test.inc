// Soft revocation changes only allow_launch: no invalidate, no replacement job.
void revoke108(const Job& job) {
    const auto seed = pearl_golden::fixed_seed;
    Coordinator coordinator;
    const auto ticket = coordinator.publish(job);

    bool revoked = false;
    int denied = 0;
    int compute_calls = 0;
    const auto allow = [&] {
        if (revoked) ++denied;
        return !revoked;
    };
    const Compute unexpected = [&](const fullk::Input&) -> fullk::Result {
        ++compute_calls;
        throw std::runtime_error("unexpected compute during revocation");
    };

    std::vector<Status> ready_status;
    const auto ready = [&](const Result& result) {
        require(!result.share, "soft revocation published a share");
        ready_status.push_back(result.status);
    };

    const auto scan = [&](std::uint32_t count, const NextPanel& next) {
        require(count == 3, "revoke test width");
        require(next() != nullptr, "first issued panel missing");
        require(next() != nullptr, "second issued panel missing");
        revoked = true;
        require(next() == nullptr, "third panel was issued during revocation");
        return std::vector<int>{-1, 0};
    };

    const auto results = coordinator.run_batch(ticket, seed, 0, 3, scan, unexpected,
                                               allow, ready);
    require(results.size() == 3, "soft revocation returned a different batch size");
    require(results[0].status == Status::miss, "already-issued miss was not preserved");
    require(results[1].status == Status::cancelled && !results[1].share,
            "hit from an issued panel was not cancelled");
    require(results[2].status == Status::cancelled && !results[2].share,
            "unissued batch tail was not cancelled");
    require(ready_status.size() == 2 && ready_status[0] == Status::miss &&
                ready_status[1] == Status::cancelled,
            "ready reported different soft-revocation outcomes");
    require(denied == 2,
            "soft revocation did not deny both the next panel and the hit admission");
    require(compute_calls == 0, "soft revocation invoked the compute backend");
    require(coordinator.current(ticket), "soft revocation invalidated the job");

    int sink_calls = 0;
    require(!coordinator.commit(results[1], [&](const Share&) {
                ++sink_calls;
                return true;
            }) && sink_calls == 0,
            "revoked hit was falsely committed");

    const auto cannot_reuse = [&](std::uint32_t index) {
        const auto old = coordinator.run_attempt(ticket, seed, index, unexpected);
        require(old.status == Status::error &&
                    old.error.find("consecutive") != std::string::npos,
                "soft revocation allowed a claimed index to be reused");
    };
    cannot_reuse(1);
    cannot_reuse(2);

    revoked = false;
    const auto resumed = coordinator.run_batch(
        ticket, seed, 3, 1,
        [&](std::uint32_t count, const NextPanel& next) {
            require(count == 1, "resume width");
            require(next() != nullptr, "resume panel missing");
            return std::vector<int>{-1};
        },
        unexpected, allow);
    require(resumed.size() == 1 && resumed[0].status == Status::miss &&
                coordinator.current(ticket),
            "same job did not continue after revocation was lifted");
    require(compute_calls == 0, "resume invoked the compute backend for a miss");
}
