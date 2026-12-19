// SPDX-License-Identifier: MIT
// Only the opt-in CPU target links this translation unit. Use the same
// thread_local entry for the diagnostic call and the ordinary proof code.
#include "../../../../native/proof/pearl_proof.cpp"
#include "proof_worker.hpp"
#include "neuro/mining_job.hpp"

#include <chrono>
#include <iostream>
#include <sys/syscall.h>
#include <unistd.h>

namespace {
using namespace neuro::host;
using Run = Result(Coordinator&, const Ticket&, const Seed&, std::uint32_t, const Compute&,
                   const Checkpoint&, bool, const std::function<bool()>&, ProofWorker*);
std::int64_t now() {
    using namespace std::chrono;
    return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
}
}

extern "C" Run original_run asm("__real_" PROOFCACHE_ISSUER);
extern "C" Run measured_run asm("__wrap_" PROOFCACHE_ISSUER);

extern "C" Result measured_run(Coordinator& coordinator, const Ticket& job_ticket,
                               const Seed& seed, std::uint32_t index, const Compute& compute,
                               const Checkpoint& checkpoint, bool deferred,
                               const std::function<bool()>& allow_launch, ProofWorker* worker) {
    if (!worker || !deferred) throw std::logic_error("requires deferred worker");
    std::int64_t begin = 0, end = 0;
    long tid = 0;
    Checkpoint warmed = [&](Stage stage, const Ticket& ticket) {
        if (checkpoint) checkpoint(stage, ticket);
        if (stage != Stage::before_proof) return;
        if (begin) throw std::logic_error("duplicate prewarm");
        worker->call([&] {
            tid = syscall(SYS_gettid);
            begin = now();
            neuro::pearl::Digest key{};
            const auto& header = ticket.job->header;
            pearl_job_key(header.data(), static_cast<int>(header.size()), key.data());
            neuro::proof::zero_digest(
                static_cast<std::size_t>(ticket.job->shape.cols) * neuro::fullk::inner, key);
            end = now();
            return true;
        });
    };
    auto result = original_run(coordinator, job_ticket, seed, index, compute, warmed,
                               deferred, allow_launch, worker);
    std::cout << "prewarm " << tid << ' ' << begin << ' ' << end << '\n';
    return result;
}
