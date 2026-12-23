// SPDX-License-Identifier: MIT
// The full prefix is known to have missed. The suffix was never issued.
#include "neuro/miner_ledger.hpp"
#include <cerrno>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <unistd.h>

namespace {
using namespace neuro::host;
namespace fs = std::filesystem;
int renames, syncs;
enum Failure { none, before_rename, after_rename, directory_sync } fault = none;
void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
template<class F> void reject(F f) {
    try { f(); } catch (const std::exception&) { return; }
    throw std::runtime_error("invalid suffix accepted");
}
Job job() {
    Job j;
    j.job_id = "suffix141";
    j.connection = 7;
    j.gzip = true;
    j.cert_version = 3;
    j.shape = {128, 128};
    j.target[2] = 8;
    for (std::size_t i = 0; i < j.header.size(); ++i)
        j.header[i] = static_cast<std::uint8_t>(i + 3);
    return j;
}
void reserve(MinerLedger& l, std::uint64_t id, unsigned end, unsigned first) {
    for (unsigned i = 0; i < end; ++i) l.reserve_attempt(id, i, true);
    for (unsigned i = 0; i < first; ++i) l.finish(id, i, AttemptOutcome::miss);
}
void recovery(const fs::path& path, Failure fail) {
    std::uint64_t id;
    {
        MinerLedger l(path, "suffix141");
        id = l.claim(job(), true).series;
        reserve(l, id, 32, 17);
        const int before = renames, flush = syncs;
        fault = fail;
        if (fail == none) {
            l.cancel_suffix(id, 17, 32);
            reject([&]{ l.cancel_suffix(id, 17, 32); });
            reject([&]{ l.finish(id, 31, AttemptOutcome::cancelled); });
            check(l.healthy() && renames == before + 1 && syncs == flush + 2,
                  "expected one durable checkpoint");
        } else {
            reject([&]{ l.cancel_suffix(id, 17, 32); });
            check(fault == none && !l.healthy(), "failed checkpoint left writer usable");
            reject([&]{ l.reserve_attempt(id, 32, true); });
        }
    }
    MinerLedger l(path, "suffix141");
    auto plan = l.claim(job());
    if (fail == before_rename) {
        check(plan.series != id && plan.index == 0 && l.folded().interrupted == 64 &&
              l.folded().cancelled == 0, "pre-rename recovery reused reserved window");
        return;
    }
    check(plan.series == id && plan.index == 32, "wrong prefix after recovery");
    for (unsigned i = 32; i < 64; ++i) {
        l.reserve_attempt(id, i, true);
        l.finish(id, i, AttemptOutcome::miss);
    }
    auto f = l.folded();
    check(f.misses == 49 && f.cancelled == 15 && !f.interrupted, "wrong fold");
}

void invalid(const fs::path& path) {
    MinerLedger l(path, "suffix141");
    auto id = l.claim(job()).series;
    reserve(l, id, 32, 17);
    const int before = renames;
    for (const auto range : {std::pair{0u,32u}, {16u,32u}, {18u,32u}, {17u,31u}, {17u,33u},
                             {32u,32u}, {32u,17u}, {17u,~0u}})
        reject([&]{ l.cancel_suffix(id, range.first, range.second); });
    reject([&]{ l.cancel_suffix(id+1, 17, 32); });
    check(before == renames, "invalid request wrote state");
    // All rejected requests left the entire reserved group intact.
    l.cancel_suffix(id, 17, 32);
    l.reserve_attempt(id, 32, true);
    l.reserve_attempt(id, 33, true);
    reject([&]{ l.cancel_suffix(id, 32, 34); }); // earlier non-miss
    l.finish(id, 32, AttemptOutcome::found);
    l.finish(id, 33, AttemptOutcome::error);
    check(renames == before + 4, "found/error failed to persist");
}
void bad_last(const fs::path& path, bool grouped) {
    MinerLedger l(path, "suffix141");
    auto id = l.claim(job()).series;
    reserve(l, id, 31, 17);
    l.reserve_attempt(id, 31, grouped);
    if (grouped) l.finish(id, 31, AttemptOutcome::found);
    int before = renames;
    reject([&]{ l.cancel_suffix(id, 17, 32); });
    check(renames == before, "invalid last slot wrote state");
    for (unsigned i = 17; i < 31; ++i) l.finish(id, i, AttemptOutcome::cancelled);
    check(renames == before + 14, "partial mutation or deferred single cancellation");
    if (!grouped) l.finish(id, 31, AttemptOutcome::cancelled);
}
} // namespace

extern "C" {
int __real_rename(const char*, const char*);
int __real_fsync(int);
int __wrap_rename(const char* from, const char* to) {
    if (fault == before_rename) {
        fault = none;
        errno = EIO;
        return -1;
    }
    if (fault == after_rename) fault = directory_sync;
    ++renames;
    return __real_rename(from, to);
}
int __wrap_fsync(int fd) {
    ++syncs;
    if (fault == directory_sync) {
        fault = none;
        errno = EIO;
        return -1;
    }
    return __real_fsync(fd);
}
}
int main(int argc, char** argv) {
    if (argc != 2 || !fs::create_directory(argv[1])) return 2;
    fs::path dir(argv[1]);
    recovery(dir/"ordinary", none);
    recovery(dir/"before", before_rename);
    recovery(dir/"after", after_rename);
    invalid(dir/"invalid");
    bad_last(dir/"found", true);
    bad_last(dir/"ungrouped", false);
    std::cout << "PASS suffix validation, one checkpoint, recovery, single transitions\n";
}
