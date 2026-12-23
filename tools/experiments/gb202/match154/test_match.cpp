// SPDX-License-Identifier: MIT
// Driver API test doubles only. No driver, context or device is needed.
#include <cuda.h>
#include <algorithm>
#include <array>
#include <climits>
#include <iostream>
#include <stdexcept>
#include <vector>

CUresult match_shared(CUfunction, CUfunction, int&, int&);

namespace {
int handles[2];
const auto first = reinterpret_cast<CUfunction>(handles);
const auto second = reinterpret_cast<CUfunction>(handles + 1);
struct Model {
    int base[2] = {3, 2};
    int limit[2] = {32, 32};
    int hit = -1;  // unique positive D with the requested occupancy
    int calls = 0;
    int fail = 0;
    int negative = 0;
    std::array<std::vector<int>, 2> probed;
} model;
int checks = 0;

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
int side(CUfunction f) {
    require(f == first || f == second, "foreign handle");
    return f == first ? 0 : 1;
}
CUresult reply(int* out, int value) {
    require(out && ++model.calls <= 36, "bad output or unbounded query count");
    if (model.fail == model.calls) return CUDA_ERROR_NOT_READY;
    *out = model.negative == model.calls ? -1 : value;
    return CUDA_SUCCESS;
}
void check(CUresult status, int expected_calls, int expected_bytes = 0,
           CUfunction x = first, CUfunction y = second) {
    int bytes = -77, target = -99;
    require(match_shared(x, y, bytes, target) == status, "unexpected return code");
    require(model.calls == expected_calls, "unexpected query count");
    if (status != CUDA_SUCCESS) {
        require(bytes == -77 && target == -99, "outputs changed on failure");
    } else {
        const int wanted = std::min(model.base[0], model.base[1]);
        require(bytes == expected_bytes && target == (bytes ? wanted : 0), "wrong result");
        require(!bytes || target > 0, "cannot launch");
        require(model.probed[0] == model.probed[1], "different probe points");
    }
    ++checks;
    model = Model{};
}
} // namespace

extern "C" CUresult CUDAAPI cuFuncGetAttribute(int* out, CUfunction_attribute key, CUfunction f) {
    require(key == CU_FUNC_ATTRIBUTE_MAX_DYNAMIC_SHARED_SIZE_BYTES, "wrong attribute");
    return reply(out, model.limit[side(f)]);
}
extern "C" CUresult CUDAAPI cuOccupancyMaxActiveBlocksPerMultiprocessor(
        int* out, CUfunction f, int threads, std::size_t dynamic) {
    const int i = side(f);
    require(threads == 128, "wrong thread count");
    if (!dynamic) return reply(out, model.base[i]);
    require(model.calls >= 4 && dynamic <= static_cast<std::size_t>(
        std::min(model.limit[0], model.limit[1])), "outside shared limit");
    auto& seen = model.probed[i];
    const int d = static_cast<int>(dynamic);
    require(seen.size() < 16 && (seen.empty() || seen.back() < d), "bad probe order");
    seen.push_back(d);
    // Non-monotone, including equal but unusable pairs, and equal values
    // below the target. An intermediate zero must not stop the search.
    const int other = d % 3 == 0 ? 1 : d % 3 == 1 ? i : 0;
    return reply(out, d == model.hit ? std::min(model.base[0], model.base[1]) : other);
}

int main() {
    check(CUDA_ERROR_INVALID_HANDLE, 0, 0, nullptr, second);
    check(CUDA_ERROR_INVALID_HANDLE, 0, 0, first, nullptr);
    model.base[0] = 0;
    check(CUDA_ERROR_INVALID_VALUE, 1);
    model.base[1] = 0;
    check(CUDA_ERROR_INVALID_VALUE, 2);
    model.base[0] = model.base[1] = 0;
    check(CUDA_ERROR_INVALID_VALUE, 1);
    model.base[0] = model.base[1];
    check(CUDA_SUCCESS, 2);
    for (int i = 1; i <= 36; ++i) {
        model.fail = i;
        check(CUDA_ERROR_NOT_READY, i);
        model.negative = i;
        check(CUDA_ERROR_INVALID_VALUE, i == 3 ? 4 : i);
    }
    for (int side = 0; side < 2; ++side) {
        for (int u = 0; u <= 16; ++u) {
            for (int hit = 0; hit <= u; ++hit) {
                if (side) std::swap(model.base[0], model.base[1]);
                model.limit[side] = u;
                model.hit = hit;
                check(CUDA_SUCCESS, 4 + 2 * (hit ? hit : u), hit);
            }
        }
        // D=17 is a valid match outside the even grid. D=18 is sampled.
        if (side) std::swap(model.base[0], model.base[1]);
        model.hit = 17;
        check(CUDA_SUCCESS, 36);
        model.hit = 18;
        if (side) std::swap(model.base[0], model.base[1]);
        check(CUDA_SUCCESS, 22, 18);
        for (int u : {17, 127, 32768, INT_MAX}) {
            model.limit[side] = u;
            model.limit[1 - side] = INT_MAX;
            model.hit = u;
            check(CUDA_SUCCESS, 36, u);
        }
    }
    std::cout << "MATCH154 " << checks << " host-only cases passed\n";
}
