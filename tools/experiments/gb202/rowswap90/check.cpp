// SPDX-License-Identifier: MIT
#include "fixture.hpp"
#include <iostream>

namespace {
using namespace neuro;
using namespace neuro::host;
enum class Mode { cancel_after, denied, gate_error, replaced, backend_error, replay, full, small };
Mode test;
unsigned entries, exits, panels, moved, returned, restored_panels;
const std::vector<int>* live;
struct Watch {
    pearl::PreparedInput& p;
    const std::vector<int> saved;
    const int* original;
    explicit Watch(pearl::PreparedInput& input)
        : p(input), saved(input.mutation_rows), original(input.mutation_rows.data()) {
        assert(!live);
        live = &p.mutation_rows;
        ++entries;
    }
    void panel(const fullk::Input& x) {
        ++panels;
        bool transfer = false;
#if defined(NEURO_ROWSWAP90) && NEURO_ROWSWAP90 == 1
        transfer = test != Mode::full && test != Mode::small && test != Mode::replay;
#endif
        if (test == Mode::full || test == Mode::small) {
            assert(x.signal_rows.empty());
            assert(x.device_fuse_a == (test == Mode::small));
        } else {
            assert(!saved.empty() && x.signal_rows == saved);
            assert((x.signal_rows.data() == original) == transfer);
            if (saved.size() > 45) assert(saved[8] == 638 && saved[45] == 638);
        }
        if (transfer) {
            assert(p.mutation_rows.empty());
            ++moved;
        } else same();
    }
    void same() const {
        assert(p.mutation_rows.data() == original && p.mutation_rows == saved);
    }
    void restored() {
        same();
        ++returned;
        if (test == Mode::cancel_after && (saved.size() == 46 || saved.size() == 64)) {
            const auto part = pearl::materialize_proof_panel(p, 632, 0);
            assert(part.shape.rows == 16 && part.shape.cols == 16);
            ++restored_panels;
        }
    }
    ~Watch() { same(); ++exits; live = nullptr; }
};
}
#include "observed.cpp"

int main() {
    for (Mode mode : {Mode::cancel_after, Mode::denied, Mode::gate_error, Mode::replaced,
                      Mode::backend_error, Mode::replay, Mode::full, Mode::small}) {
        test = mode;
        const unsigned count = mode == Mode::cancel_after ? 64 : 1;
        for (unsigned n = 0; n < count; ++n) {
            Coordinator c;
            auto job = job90();
            if (mode == Mode::small) job.shape = {128, 128};
            const auto ticket = c.publish(job);
            const auto index = count == 64 ? n : (mode == Mode::small ? 0u : 45u);
            c.restore_progress(ticket, seed90(), index);
            unsigned called = 0, after = 0, admitted = 0;
            const auto allowed = [&] {
                ++admitted;
                if (mode == Mode::replaced) c.invalidate();
                if (mode == Mode::gate_error) throw std::runtime_error("admission probe");
                return mode != Mode::denied;
            };
            const auto compute = [&](const fullk::Input& x) {
                ++called;
                assert(live && admitted);
                if (mode == Mode::backend_error || mode == Mode::replay) {
                    c.invalidate();
                    throw std::runtime_error("backend probe");
                }
                if (mode == Mode::cancel_after) assert(x.signal_rows.size() == index + 1);
                return fullk::Result{}; // Explicit cancellation at after_compute, no claimed result.
            };
            if (mode == Mode::replay) {
                const auto scan = [](std::uint32_t size, const NextPanel& next) {
                    assert(size == 1);
                    const auto* x = next();
                    assert(x && x->signal_rows.size() == 46 && x->signal_rows[45] == 638);
                    return std::vector<int>{0}; // Force a replay, then throw in the callback.
                };
                auto r = c.run_batch(ticket, seed90(), index, 1, scan, compute, allowed);
                assert(r.size() == 1 && r[0].status == Status::error && called == 1);
                assert(r[0].error.find("backend probe") != std::string::npos && !r[0].share);
                continue;
            }
            const auto checkpoint = [&](Stage stage, const Ticket&) {
                if (stage == Stage::after_compute) {
                    assert(live && live->size() == index + 1);
                    ++after;
                    c.invalidate();
                }
            };
            const auto r = c.run_attempt(ticket, seed90(), index, compute, checkpoint,
                                         mode != Mode::full, allowed);
            const bool error = mode == Mode::gate_error || mode == Mode::backend_error;
            assert(r.status == (error ? Status::error : Status::cancelled) && !r.share);
            assert(admitted == 1 && called == (mode == Mode::cancel_after || mode == Mode::full ||
                                               mode == Mode::small || mode == Mode::backend_error));
            assert(after == (called && !error));
            if (error) assert(r.error.find("probe") != std::string::npos);
            if (mode == Mode::denied || mode == Mode::gate_error) {
                const auto retry = c.run_attempt(ticket, seed90(), index, compute, {}, true, allowed);
                assert(retry.status == Status::error && admitted == 1 && !called);
            }
        }
    }
    assert(entries == 71 && entries == exits && panels == entries && returned == 66 && restored_panels == 2);
#if defined(NEURO_ROWSWAP90) && NEURO_ROWSWAP90 == 1
    assert(moved == 68);
#else
    assert(!moved);
#endif
    std::cout << "entries=" << entries << " moved=" << moved << " exits=" << exits
              << " returned=" << returned << " materialized=" << restored_panels << '\n';
}
