// SPDX-License-Identifier: MIT
#include "fake_cuda.hpp"

cudaError_t f::launch_fullk(const std::int8_t*, const std::int8_t*, std::uint32_t*,
                           std::int32_t*, Shape, cudaStream_t) { std::abort(); }

int main() {
    f::Input in{};
    in.shape = shape;
    in.device_fuse_a = in.device_jackpot = true;
    in.signal_rows = {0};
    in.changed_row = 0;
    in.signal_stamp = in.bt_resident_stamp = 1;
    in.signal_a.resize(f::inner);
    in.bt.resize(shape.cols * f::inner);
    h::HostSubmission issue;
    const auto run = [&] { return h::detail::compute_pinned_winner(in, 0, nullptr, &issue); };
    const auto reject = [&] {
        issue = {};
        try { run(); } catch (const std::runtime_error&) { assert(!pending); return; }
        throw std::runtime_error("expected failure");
    };
    expect_slot = fail_alloc = true;
    reject();
    assert(!staging && !launches);
    assert(!run().jackpot_hit && allocations == 1);
    result = f::tile_count(shape) - 1;
    const auto hit = run();
    assert(hit.jackpot_hit && hit.winner && hit.jackpot_row == 1528 && hit.jackpot_col == 5104);
    assert(hit.winner->words.back() == 0x5a5a5a5au);
    ++result;
    reject();
    result = 0;
    fail_copy = true;
    reject();
    assert(issue.marks[h::HostSubmission::done] == h::HostSubmission::Clock::time_point{});
    fail_sync = true;
    const auto prior = syncs;
    reject();
    assert(syncs >= prior + 2 && issue.marks[h::HostSubmission::done] == h::HostSubmission::Clock::time_point{});
    assert(run().jackpot_hit && allocations == 1);
    // A one-panel batch shares the index slot. Its returned result owns its
    // value even when the next controlled call overwrites the slot.
    result = 123;
    const auto batch = h::scan_cuda_batch(1, [&] { return &in; }, 0);
    result = miss;
    assert(!run().jackpot_hit && allocations == 1);
    assert(batch.size() == 1 && batch.front() == 123);
    result = 0;
    expect_slot = false;
    assert(h::compute_cuda(in, 0, h::TranscriptDownload::winner).jackpot_hit);
    assert(h::scan_resident_jackpot(in.a_noise_seed.data(), in.jackpot_bound.data(), shape, 0) == 0);
    h::suspend_compute();
    assert(frees == 1 && !staging);
    h::resume_compute();
    expect_slot = true;
    result = miss;
    assert(!run().jackpot_hit && allocations == 2);
    h::suspend_compute();
    assert(frees == allocations && !pending);
    h::resume_compute();
    std::puts("PASS simulated readback, host only");
}
