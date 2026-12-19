// SPDX-License-Identifier: MIT
// Real coordinator, donor, and input preparation. The compute callback is synthetic.
#include "neuro/mining_job.hpp"
#include "neuro/compute_suspend.hpp"
#include "row_owner.hpp"
#ifdef NEURO_ROWPEND48
// The adapter is already compiled separately. Only import the host fixture.
#undef NEURO_ROWUSE47
#include "../rowpend48/host_fixture.hpp"
#endif
#include <cassert>
#include <cstdio>
#include <stdexcept>
#ifdef NDEBUG
#error "Run with assertions enabled"
#endif

static unsigned fills;
extern "C" int __real_pearl_fill_random_a_row(const uint8_t*, int, int, int, int8_t*, int*);
extern "C" int __wrap_pearl_fill_random_a_row(const uint8_t* s, int n, int m, int k,
                                              int8_t* a, int* row) {
    ++fills;
    return __real_pearl_fill_random_a_row(s, n, m, k, a, row);
}

namespace {
using namespace neuro;
using namespace neuro::host;
using pearl::RowOwner;
struct Trial {
    Coordinator jobs;
    RowOwner owner;
    Seed seed{};
    Ticket ticket;
    std::vector<fullk::Input> panels;
    unsigned launches = 0, admissions = 0, controls = 0, before_compute = 0;
    explicit Trial(int variant) {
        Job j;
        j.connection = 1;
        j.job_id = "synthetic";
        j.header.fill(42);
        j.target.back() = 1;
        j.shape = {1536, 5120};
        seed[0] = static_cast<std::uint8_t>(variant);
        ticket = jobs.publish(j);
    }

    Result run(unsigned index, bool use, const Checkpoint& step = {},
               bool permit = true, bool predict = true, bool fail = false) {
        const auto start = fills;
        return jobs.run_with_worker(ticket, seed, index, [&](const fullk::Input& x) {
            assert(x.device_jackpot && x.device_fuse_a && x.signal_attempt == index);
            before_compute = fills - start;
            ++launches;
            panels.push_back(x);
#ifdef NEURO_ROWPEND48
            expect_slot = true;
            auto y = detail::compute_pending_winner(x, 0, nullptr, nullptr,
                predict ? RowOwner::pending : nullptr, &owner);
            assert(!pending);
#else
            if (predict) RowOwner::pending(&owner);
            fullk::Result y;
            y.jackpot_evaluated = true;
#endif
            if (fail) throw std::runtime_error("test failure after pending");
            return y;
        }, step, true, [&] { ++admissions; return permit; },
            nullptr, [&] { ++controls; }, use ? &owner : nullptr);
    }
};

bool sequence(bool use, std::vector<fullk::Input>& reference) {
    Trial t(1);
    const auto start = fills;
    unsigned prepares = 0;
    for (unsigned i = 0; i < pearl::max_attempts; ++i) {
        const auto r = t.run(i, use);
        assert(r.status == Status::miss && r.ticket.attempt && r.ticket.attempt->index == i);
        assert(r.tiles_scanned == fullk::tile_count(t.ticket.job->shape));
        prepares += t.before_compute;
    }
    const auto total = fills - start;
    std::printf("owner=%d attempts=%u generator=%u prepare=%u pending=%u\n",
                int(use), t.launches, total, prepares, total - prepares);
    assert(t.launches == pearl::max_attempts && t.admissions == t.launches);
    assert(t.controls >= 2 * t.launches && t.jobs.series_complete(t.ticket));
    if (use) {
        assert(t.panels.size() == reference.size());
        for (std::size_t i = 0; i < reference.size(); ++i) {
            const auto& a = t.panels[i];
            const auto& b = reference[i];
            assert(a.signal_stamp && a.signal_stamp != b.signal_stamp);
            assert(a.signal_a == b.signal_a && a.signal_rows == b.signal_rows &&
                   a.signal_attempt == b.signal_attempt && a.changed_row == b.changed_row &&
                   a.a_noise_seed == b.a_noise_seed && a.a_noise_label == b.a_noise_label &&
                   a.jackpot_bound == b.jackpot_bound);
        }
    } else {
        reference = std::move(t.panels);
    }
    return total == pearl::max_attempts && prepares == (use ? 1u : pearl::max_attempts);
}

enum class Stop { rejected, wrong_seed, unbound, hold, failed, disabled, stale, reset, exception };
void stop(Stop how) {
    Trial t(10 + static_cast<int>(how));
    auto step = [&](Stage stage, const Ticket&) {
        if (stage != Stage::after_compute) return;
        if (how == Stop::hold) suspend_compute(false);
        if (how == Stop::stale) t.jobs.invalidate();
        if (how == Stop::exception) throw std::runtime_error("after compute");
    };
    const auto first = t.run(0, true, step, true, how != Stop::disabled, how == Stop::failed);
    if (how == Stop::hold) resume_compute();
    const auto expected = how == Stop::stale ? Status::cancelled :
        (how == Stop::failed || how == Stop::exception) ? Status::error : Status::miss;
    assert(first.status == expected && t.admissions == 1 && t.launches == 1);
    if (how == Stop::reset) t.owner.reset();
    if (how == Stop::rejected || how == Stop::unbound || how == Stop::wrong_seed) {
        if (how == Stop::wrong_seed) t.seed.back() ^= 1;
        const auto invalid = how == Stop::unbound
            ? t.jobs.run_with_worker(t.ticket, t.seed, 0, {}, {}, true, {}, nullptr, {}, &t.owner)
            : t.run(how == Stop::wrong_seed ? 1 : 0, true);
        if (how == Stop::wrong_seed) t.seed.back() ^= 1;
        assert(invalid.status == Status::error && t.launches == 1 && t.admissions == 1);
    }
    if (how == Stop::stale) {
        auto job = *t.ticket.job;
        t.ticket = t.jobs.publish(job);
        t.jobs.restore_progress(t.ticket, t.seed, 1);
    }
    const auto next = t.run(1, true);
    assert(next.status == Status::miss && t.before_compute == 1);
    assert(t.launches == 2 && t.admissions == 2);
}

void admission() {
    Trial t(80);
    assert(t.run(0, true).status == Status::miss);
    assert(t.run(1, true, {}, false).status == Status::cancelled);
    assert(t.admissions == 2 && t.launches == 1);
    assert(t.run(1, true).status == Status::error);
    assert(t.run(2, true).status == Status::miss && t.before_compute == 1);
    assert(t.admissions == 3 && t.launches == 2);
}
}
int main() {
    std::vector<neuro::fullk::Input> reference;
    const bool plain = sequence(false, reference);
    const bool forecast = sequence(true, reference);
    if (!plain || !forecast) return 2;
    for (auto mode : {Stop::rejected, Stop::wrong_seed, Stop::unbound, Stop::hold,
                      Stop::failed, Stop::disabled, Stop::stale, Stop::reset, Stop::exception})
        stop(mode);
    admission();
#ifdef NEURO_ROWPEND48
    suspend_compute();
    assert(!pending && !staging && frees == allocations);
    resume_compute();
    std::puts("PASS simulated pinned readback");
#endif
    std::puts("PASS 10 fallback cases");
}
