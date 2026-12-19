// SPDX-License-Identifier: MIT
// Test link only. Keep the actual CLI, host dispatch and engine. Never launch GPU work.
#undef NEURO_ROWUSE47
#include "../rowpend48/host_fixture.hpp"

static unsigned normal_rows, pending_rows;

extern "C" {
cudaError_t __wrap_cudaGetDeviceCount(int* n) { *n = 1; return cudaSuccess; }
cudaError_t __wrap_cudaDeviceGetPCIBusId(char* bus, int size, int) {
    assert(size > 0);
    bus[0] = 0;
    return cudaSuccess;
}
cudaError_t __wrap_cudaDeviceReset() { return cudaSuccess; }
cudaError_t __wrap_cudaStreamQuery(cudaStream_t) { return cudaSuccess; }
cudaError_t __wrap_cudaStreamDestroy(cudaStream_t) { return cudaSuccess; }
int __real_pearl_fill_random_a_row(const uint8_t*, int, int, int, int8_t*, int*);
int __wrap_pearl_fill_random_a_row(const uint8_t* s, int n, int m, int k, int8_t* a, int* row) {
    // The test transport leaves the index unreadable until stream synchronization.
    if (pending) ++pending_rows;
    else ++normal_rows;
    return __real_pearl_fill_random_a_row(s, n, m, k, a, row);
}

int __real_main(int, char**);
int __wrap_main(int argc, char** argv) {
    dense = std::getenv("ROW53_DENSE") != nullptr;
    expect_slot = !dense;
    const int rc = __real_main(argc, argv);
    assert(!pending && destroyed == created);
    std::printf("ROW53 %u %u %u %u %u %u\n", normal_rows, pending_rows,
                launches, allocations, created, recorded);
    return rc;
}
}
