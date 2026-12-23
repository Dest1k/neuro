// SPDX-License-Identifier: MIT
// Host-only harness. Link directly with occupancy.cpp and no driver library.
#include <cuda.h>

#include <array>
#include <climits>
#include <cstddef>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

CUresult describe_pair(CUdevice, CUfunction, CUfunction, std::ostream&);

namespace {
int handles[2];
const auto x1 = reinterpret_cast<CUfunction>(&handles[0]);
const auto one = reinterpret_cast<CUfunction>(&handles[1]);
constexpr int device = 4;
constexpr std::array<int, 7> nominal{188, 168, 32784, 3, 178, 32784, 2};
auto values = nominal;
int calls, fail_at, checks;

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

CUresult respond(int* result, int slot) {
    require(calls++ == slot && result, "unexpected call or order");
    if (calls == fail_at) return CUDA_ERROR_NOT_READY;
    *result = values.at(slot);
    return CUDA_SUCCESS;
}
int offset(CUfunction kernel) {
    require(kernel == x1 || kernel == one, "wrong function");
    return kernel == x1 ? 1 : 4;
}

void expect(CUresult status, int count, const std::string& line = {},
            CUfunction a = x1, CUfunction b = one) {
    calls = 0;
    std::ostringstream stream;
    stream << "prefix\n";
    require(describe_pair(device, a, b, stream) == status, "unexpected status");
    require(calls == count, "driver calls after error");
    require(stream.str() == "prefix\n" + line, "missing, incorrect or partial report");
    ++checks;
}
} // namespace

extern "C" CUresult CUDAAPI cuDeviceGetAttribute(int* out, CUdevice_attribute key, CUdevice dev) {
    require(dev == device && key == CU_DEVICE_ATTRIBUTE_MULTIPROCESSOR_COUNT, "device attribute");
    return respond(out, 0);
}
extern "C" CUresult CUDAAPI cuFuncGetAttribute(int* out, CUfunction_attribute key, CUfunction f) {
    require(key == CU_FUNC_ATTRIBUTE_NUM_REGS || key == CU_FUNC_ATTRIBUTE_SHARED_SIZE_BYTES,
            "function attribute");
    return respond(out, offset(f) + int(key == CU_FUNC_ATTRIBUTE_SHARED_SIZE_BYTES));
}
extern "C" CUresult CUDAAPI cuOccupancyMaxActiveBlocksPerMultiprocessor(
        int* out, CUfunction f, int threads, std::size_t dynamic) {
    require(threads == 128 && dynamic == 0, "wrong launch geometry");
    return respond(out, offset(f) + 2);
}

int main() {
    expect(CUDA_SUCCESS, 7, "188 168 32784 3 178 32784 2 1 2 1\n");
    expect(CUDA_ERROR_INVALID_HANDLE, 0, {}, nullptr, one);
    expect(CUDA_ERROR_INVALID_HANDLE, 0, {}, x1, nullptr);
    for (int i = 1; i <= 7; ++i) {
        fail_at = i;
        expect(CUDA_ERROR_NOT_READY, i);
    }
    fail_at = 0;
    for (int i = 0; i < 7; ++i) {
        values = nominal;
        values[i] = -1;
        const int stop = i == 0 ? 1 : i < 4 ? 4 : 7;
        expect(CUDA_ERROR_INVALID_VALUE, stop);
        if (i % 3 == 0) {
            values[i] = 0;
            expect(CUDA_ERROR_INVALID_VALUE, stop);
        }
    }

    // Independent reference: issue slots until all 480 blocks fit.
    const auto waves = [](int sm, int limit) {
        int n = 0;
        for (long long remaining = 480; remaining > 0; remaining -= 1LL * sm * limit) ++n;
        return n;
    };
    for (const int sm : {1, 119, 120, 159, 160, 188, 239, 240, 241, 479, 480, INT_MAX}) {
        for (const int left : {1, 2, 3, 4, INT_MAX}) {
            for (const int right : {1, 2, 3, 4, INT_MAX}) {
                values = {sm, 32, 0, left, 64, 128, right};
                const int w1 = waves(sm, left), w2 = waves(sm, right);
                std::ostringstream line;
                for (int v : values) line << v << ' ';
                line << w1 << ' ' << w2 << ' ' << (w1 != w2) << '\n';
                expect(CUDA_SUCCESS, 7, line.str());
            }
        }
    }
    std::cout << "OCC153 " << checks << " host-only cases passed\n";
}
