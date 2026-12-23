#include <cuda.h>

#include <cstddef>
#include <cstdint>
#include <ostream>

namespace {

constexpr int kThreadsPerBlock = 128;
constexpr std::int64_t kPanelCtas = 480;

struct FunctionLimits {
    int registers = 0;
    int static_shared = 0;
    int blocks_per_sm = 0;
};

CUresult read_limits(CUfunction function, FunctionLimits& limits) {
    if (function == nullptr) return CUDA_ERROR_INVALID_HANDLE;

    int registers = 0;
    CUresult status = cuFuncGetAttribute(
        &registers, CU_FUNC_ATTRIBUTE_NUM_REGS, function);
    if (status != CUDA_SUCCESS) return status;

    int static_shared = 0;
    status = cuFuncGetAttribute(
        &static_shared, CU_FUNC_ATTRIBUTE_SHARED_SIZE_BYTES, function);
    if (status != CUDA_SUCCESS) return status;

    int blocks = 0;
    status = cuOccupancyMaxActiveBlocksPerMultiprocessor(
        &blocks, function, kThreadsPerBlock, static_cast<std::size_t>(0));
    if (status != CUDA_SUCCESS) return status;

    if (registers < 0 || static_shared < 0 || blocks <= 0)
        return CUDA_ERROR_INVALID_VALUE;

    limits = {registers, static_shared, blocks};
    return CUDA_SUCCESS;
}

std::int64_t panel_waves(int sm, int blocks_per_sm) {
    const std::int64_t capacity =
        static_cast<std::int64_t>(sm) *
        static_cast<std::int64_t>(blocks_per_sm);
    return (kPanelCtas + capacity - 1) / capacity;
}

}  // namespace

// Emits one numeric line only after all queries and validations succeed:
// sm x1_regs x1_shared x1_blocks one_regs one_shared one_blocks
// x1_waves480 one_waves480 waves_distinguishable
CUresult describe_pair(CUdevice dev, CUfunction x1, CUfunction one,
                       std::ostream& out) {
    if (x1 == nullptr || one == nullptr) return CUDA_ERROR_INVALID_HANDLE;

    int sm = 0;
    CUresult status = cuDeviceGetAttribute(
        &sm, CU_DEVICE_ATTRIBUTE_MULTIPROCESSOR_COUNT, dev);
    if (status != CUDA_SUCCESS) return status;
    if (sm <= 0) return CUDA_ERROR_INVALID_VALUE;

    FunctionLimits first{};
    FunctionLimits second{};
    status = read_limits(x1, first);
    if (status != CUDA_SUCCESS) return status;
    status = read_limits(one, second);
    if (status != CUDA_SUCCESS) return status;

    const auto first_waves = panel_waves(sm, first.blocks_per_sm);
    const auto second_waves = panel_waves(sm, second.blocks_per_sm);

    out << sm << ' '
        << first.registers << ' ' << first.static_shared << ' '
        << first.blocks_per_sm << ' '
        << second.registers << ' ' << second.static_shared << ' '
        << second.blocks_per_sm << ' '
        << first_waves << ' ' << second_waves << ' '
        << (first_waves != second_waves ? 1 : 0) << '\n';
    return CUDA_SUCCESS;
}
