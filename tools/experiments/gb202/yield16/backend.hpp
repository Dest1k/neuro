// SPDX-License-Identifier: MIT
#pragma once
#include "neuro/mining_job.hpp"
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace y16 {
using namespace neuro::host;
inline void require(bool ok, const char* text) {
    if (!ok) throw std::runtime_error(text);
}
struct Snapshot {
    std::uint64_t context, stream, free_bytes, total_bytes;
    bool resident;
};
void init();
void reclaim();
bool outstanding();       // scanner thread under its cache lock
void check_release();     // controller thread after suspend_compute returns
Snapshot snapshot();      // scanner thread outside the scan and leases
std::vector<int> scan(std::uint32_t count, const NextPanel& next);
}
