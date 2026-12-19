// SPDX-License-Identifier: MIT
// Shared only by the two offline, serialized admission fixtures.
#pragma once
#include "neuro/inference_gate.hpp"
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <string>

namespace clock_local {
using Ms = std::int64_t;
using neuro::host::Heartbeat;

// Opaque identities below stand for already validated values. In particular,
// continuity must come from outside a restorable VM. No fields are derived
// from wall time. This is a local typed fixture, not a wire format.
struct Context {
    std::uint64_t boot, time_namespace, session, generation, continuity, plan, issue;
    bool same(const Context& b) const {
        return boot == b.boot && time_namespace == b.time_namespace && session == b.session &&
               generation == b.generation && continuity == b.continuity && plan == b.plan &&
               issue == b.issue;
    }
};
struct Frame {
    Context id;
    Ms prepared, seq;
    int duty, trim;
};

class Trial {
    const Context bound;
    const Ms issued;
    Ms last, stamp = 0, seq = 0;
    bool consumed = false, revoked = false;
    Heartbeat timer;
    std::string line;

    bool fail() {
        revoked = true;
        return false;
    }
    bool advance(Ms now) {
        // Bound the entire trial from local issue. Even a fresh publication
        // cannot bridge a gap in observation or restart the hard deadline.
        if (revoked || now < last || now - issued >= 55000 ||
            (consumed && (seq ? now >= timer.expiry_ms() : now - stamp >= 350)))
            return fail();
        last = now;
        return true;
    }

public:
    Trial(Context id, Ms now) : bound(id), issued(now), last(now) {
        if (now <= 0 || now > std::numeric_limits<Ms>::max() - 55350 ||
            !id.boot || !id.time_namespace || !id.session || !id.generation ||
            !id.continuity || !id.plan || !id.issue) throw std::invalid_argument("missing binding");
    }
    bool terminal() const { return revoked; }
    Trial(const Trial&) = delete;
    Trial& operator=(const Trial&) = delete;
    // Local issue time precedes the round trip. A peer timestamp cannot
    // extend the deadline. The caller represents a single serialized owner.
    bool consume(Context response, Ms now, bool witnessed) {
        if (!advance(now) || consumed || !witnessed || !bound.same(response) ||
            now - issued >= 15000) return fail();
        stamp = now;
        consumed = true;
        return true;
    }
    bool receive(const Frame& f, Ms now) {
        if (!advance(now) || !consumed || !bound.same(f.id) || f.prepared < issued ||
            f.prepared < stamp || f.prepared > now || f.seq <= 0 || f.seq - 1 != seq ||
            (!seq && (f.duty != 0 || f.trim != 1))) return fail();
        // Exercise the existing parser and its exact 350 ms lifetime. This
        // string stays inside the test. Never feed boot stamps to a NIF1 peer.
        line = "NIF1 " + std::to_string(f.prepared) + " " + std::to_string(f.seq) + " " +
               std::to_string(f.duty) + " " + std::to_string(f.trim) + "\n";
        if (timer.accept(line, now, now).permille < 0) return fail();
        seq = f.seq;
        stamp = f.prepared;
        return true;
    }
    // Called at the last possible point, after preparation, not at read time.
    // The independently verified site state and external witness are inputs.
    bool admit(Context actual, Ms now, bool safe, bool witnessed) {
        if (!advance(now) || !consumed || !bound.same(actual) || !safe || !witnessed)
            return fail();
        const auto grant = timer.accept(line, now, now);
        if (grant.permille < 0) return fail();
        return grant.permille > 0;
    }
};
} // namespace clock_local
