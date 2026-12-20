// SPDX-License-Identifier: MIT
#pragma once
#include "neuro/mining_job.hpp"
#include <cassert>

// Same deterministic input as attempt_cuda_bench, with a collision at 8 and 45.
inline neuro::host::Job job90() {
    neuro::host::Job j;
    j.job_id = "rowswap90";
    j.connection = 1;
    j.shape = {1536, 5120};
    for (unsigned i = 0; i < j.header.size(); ++i) j.header[i] = (7 * i + 11) & 255;
    return j;
}
inline neuro::host::Seed seed90() {
    neuro::host::Seed s;
    for (unsigned i = 0; i < s.size(); ++i) s[i] = (13 * i * i + 17 * i + 29) & 255;
    return s;
}
