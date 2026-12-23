#include <cuda.h>

#include <cstddef>
#include <cstdint>

namespace {

constexpr int kThreadsPerBlock = 128;
constexpr int kProbeCount = 16;

CUresult occupancy_at(CUfunction function, int dynamic_shared, int& blocks) {
    int value = 0;
    const CUresult status = cuOccupancyMaxActiveBlocksPerMultiprocessor(
        &value, function, kThreadsPerBlock,
        static_cast<std::size_t>(dynamic_shared));
    if (status != CUDA_SUCCESS) return status;
    // A baseline must support a launch. At a positive probe a zero
    // only disqualifies this point, not the remaining candidates.
    if (value < 0 || (dynamic_shared == 0 && value == 0))
        return CUDA_ERROR_INVALID_VALUE;
    blocks = value;
    return CUDA_SUCCESS;
}

}  // namespace

CUresult match_shared(CUfunction x1, CUfunction one, int& bytes, int& target) {
    if (x1 == nullptr || one == nullptr) return CUDA_ERROR_INVALID_HANDLE;

    int x1_blocks = 0;
    int one_blocks = 0;
    CUresult status = occupancy_at(x1, 0, x1_blocks);
    if (status != CUDA_SUCCESS) return status;
    status = occupancy_at(one, 0, one_blocks);
    if (status != CUDA_SUCCESS) return status;

    if (x1_blocks == one_blocks) {
        bytes = 0;
        target = 0;
        return CUDA_SUCCESS;
    }

    int x1_max = 0;
    int one_max = 0;
    status = cuFuncGetAttribute(
        &x1_max, CU_FUNC_ATTRIBUTE_MAX_DYNAMIC_SHARED_SIZE_BYTES, x1);
    if (status != CUDA_SUCCESS) return status;
    status = cuFuncGetAttribute(
        &one_max, CU_FUNC_ATTRIBUTE_MAX_DYNAMIC_SHARED_SIZE_BYTES, one);
    if (status != CUDA_SUCCESS) return status;
    if (x1_max < 0 || one_max < 0) return CUDA_ERROR_INVALID_VALUE;

    const int common_max = x1_max < one_max ? x1_max : one_max;
    if (common_max <= 0) {
        bytes = 0;
        target = 0;
        return CUDA_SUCCESS;
    }

    const int wanted = x1_blocks < one_blocks ? x1_blocks : one_blocks;
    int previous = 0;
    for (int i = 1; i <= kProbeCount; ++i) {
        const std::int64_t scaled =
            static_cast<std::int64_t>(common_max) * i / kProbeCount;
        const int candidate = static_cast<int>(scaled);
        if (candidate <= 0 || candidate == previous) continue;
        previous = candidate;

        int x1_at = 0;
        int one_at = 0;
        status = occupancy_at(x1, candidate, x1_at);
        if (status != CUDA_SUCCESS) return status;
        status = occupancy_at(one, candidate, one_at);
        if (status != CUDA_SUCCESS) return status;
        if (x1_at == wanted && one_at == wanted) {
            bytes = candidate;
            target = wanted;
            return CUDA_SUCCESS;
        }
    }

    bytes = 0;
    target = 0;
    return CUDA_SUCCESS;
}
