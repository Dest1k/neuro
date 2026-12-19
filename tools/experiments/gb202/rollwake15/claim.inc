// SPDX-License-Identifier: MIT
#include <cerrno>

extern "C" int __real_fsync(int);
extern "C" neuro::host::MinerPlan
__real__ZN5neuro4host11MinerLedger5claimERKNS0_3JobEbb(
    neuro::host::MinerLedger* self, const neuro::host::Job& job,
    bool precover_new, bool precover_window);

extern "C" neuro::host::MinerPlan
__wrap__ZN5neuro4host11MinerLedger5claimERKNS0_3JobEbb(
    neuro::host::MinerLedger* self, const neuro::host::Job& job,
    bool precover_new, bool precover_window) {
    if (!test || !armed || test->stats.attempts != 64 || test->claim_entry)
        return __real__ZN5neuro4host11MinerLedger5claimERKNS0_3JobEbb(
            self, job, precover_new, precover_window);

    const int incoming = errno;
    test->claim_entry = stamp();
    {
        std::lock_guard<std::mutex> lock(test->mu);
        test->entered = true;
        test->cv.notify_all();
    }
    {
        std::unique_lock<std::mutex> lock(test->mu);
        check(test->cv.wait_for(lock, std::chrono::seconds(15),
                                [&] { return test->released; }),
              "release claim");
    }
    test->claim_start = stamp();
    errno = incoming;
    const auto plan = __real__ZN5neuro4host11MinerLedger5claimERKNS0_3JobEbb(
        self, job, precover_new, precover_window);
    const int result_errno = errno;
    test->claim_return = stamp();
    errno = result_errno;
    return plan;
}

extern "C" int __wrap_fsync(int fd) {
    if (!test || !armed || !test->claim_start || test->claim_return)
        return __real_fsync(fd);

    const int incoming = errno;
    struct stat info {};
    check(::fstat(fd, &info) == 0, "identify fsync descriptor");
    const bool directory = S_ISDIR(info.st_mode);
    errno = incoming;
    if (!directory) return __real_fsync(fd);

    if (!test->dir_entry) test->dir_entry = stamp();
    errno = incoming;
    const int result = __real_fsync(fd);
    const int result_errno = errno;
    if (!test->dir_return) test->dir_return = stamp();
    errno = result_errno;
    return result;
}
