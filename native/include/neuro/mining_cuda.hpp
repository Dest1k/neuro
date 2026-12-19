// SPDX-License-Identifier: MIT
#pragma once

#include "neuro/fullk.hpp"

#include <functional>
#include <string>

namespace neuro::host {

enum class TranscriptDownload { full, winner };

// GPU stream intervals in microseconds. The initial interval includes uploads
// and noise preparation, scan includes the index clear. The winner interval
// spans the host decision after index readback and is zero on a miss.
struct HostSubmission;
struct CudaSample {
    double initial_us = 0, fullk_us = 0, scan_us = 0, index_us = 0, winner_us = 0;
};

// Synchronous, bounded CUDA compute callback for the host Coordinator.
// The call validates host inputs before touching CUDA, then synchronizes its
// stream before returning. Device buffers for the same shape are kept for the
// next call; a different shape or device releases that resident set first.
// suspend_compute blocks a new call and, once the in-flight lease ends, frees
// those buffers without destroying the stream, the process, or the attempt
// prefix. resume_compute allocates again on the next call.
// A nonzero Input::bt_resident_stamp skips the Bt upload when that stamp's
// bytes are still in the resident device buffer. Reallocation clears it.
// Input::device_fuse_a builds noisy A on device from signal_a. A matching
// signal_stamp uploads only the changed row when the attempt advances by one.
// A 4096-byte signal_a is that row, not a full matrix indexed by changed_row.
// An empty signal or Bt with a nonzero stamp is read from the process cache
// when the device no longer holds it.
// Input::device_jackpot scans that transcript on device. A miss returns an
// empty transcript and jackpot_hit false. Hits download the full transcript
// by default. TranscriptDownload::winner requires device_jackpot and returns
// only the 32 words at the winning 8x16 anchor in Result::winner.
// Optional timing requires winner mode. Samples use the existing stream
// completion points and are published only after the final successful read.
// final_c is empty because the kernel is launched with a
// null final matrix. It does not submit shares.
// The library is built when NEURO_ENABLE_CUDA is enabled. The pool replay
// client that links it still requires the proof library.
fullk::Result compute_cuda(const fullk::Input& input, int device,
                           TranscriptDownload download = TranscriptDownload::full,
                           CudaSample* sample = nullptr, HostSubmission* issue = nullptr);
#if defined(NEURO_PININDEX44)
namespace detail {
// Explicit opt-in. The regular entry point also replays batch winners.
fullk::Result compute_pinned_winner(const fullk::Input& input, int device,
                                    CudaSample* sample = nullptr, HostSubmission* issue = nullptr);
}
#endif
// Standalone only. One stream, up to 32 compact or 8 wide panels and one readback.
// Entries are row-major tile indices, -1 for no hit. A hit is replayed with
// compute_cuda and checked by the Coordinator before it can become a share.
// pending may perform host work after enqueueing a complete batch. It runs
// synchronously under the compute lease and CUDA cache lock. Do not enter
// another compute, suspend or device-management operation from this callback.
std::vector<int> scan_cuda_batch(std::uint32_t count,
                                 const std::function<const fullk::Input*()>& next, int device,
                                 const std::function<void()>& pending = {});
// Exclusive executable only, between synchronous attempts on its sole GPU
// worker. Never use inside an application sharing this CUDA context.
void reclaim_idle_cuda_context();
int cuda_device_count();
std::string cuda_device_name(int device);
std::string cuda_pci_bus(int device);

// Scan the transcript left by the last compute_cuda for this shape and device.
// Does not relaunch GEMM. Returns the first meeting tile index, or -1.
// The next compute_cuda or suspend overwrites that transcript.
int scan_resident_jackpot(const std::uint8_t seed[32], const std::uint8_t bound[32],
                          fullk::Shape shape, int device);

} // namespace neuro::host
