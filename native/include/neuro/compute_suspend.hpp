// SPDX-License-Identifier: MIT
#pragma once

namespace neuro::host {

// Cooperative pause for the mining compute path. The process stays up, the
// Coordinator's consumed attempt prefix is not rewritten, and no CUDA context
// is reset. Call from a thread that is not inside await_compute_slot,
// ComputeLease, or the release hook.
//
// suspend_compute waits until every ComputeLease has ended, then runs the
// release hook (the CUDA build frees device buffers and keeps the stream).
// resume_compute lets the next lease in. await_compute_slot only waits; it
// does not hold a lease across host preparation.
// Only from the sequential compute worker, between GPU calls. Leaves the
// operator's pause untouched, including when both sources request trim.
void trim_compute_buffers();
void suspend_compute();
void resume_compute();
bool compute_suspended() noexcept;
void await_compute_slot();

class ComputeLease {
public:
    // A worker can enclose admission and synchronous CUDA in one lease.
    // Nested leases on that thread are part of the same in-flight attempt.
    explicit ComputeLease(bool try_only = false);
    explicit operator bool() const noexcept { return entered; }
    ~ComputeLease();
    ComputeLease(const ComputeLease&) = delete;
    ComputeLease& operator=(const ComputeLease&) = delete;
private:
    bool entered = false;
};

// One hook. The CUDA backend registers the buffer release. The hook runs on
// the suspend caller after in-flight leases have ended, while new leases are
// still blocked. It must not call suspend, resume, await, or ComputeLease.
using ComputeReleaseHook = void (*)() noexcept;
void set_compute_release_hook(ComputeReleaseHook hook) noexcept;

}  // namespace neuro::host
