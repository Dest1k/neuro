// SPDX-License-Identifier: MIT
#include "neuro/miner_telemetry.hpp"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <climits>
#include <cstring>
#endif

namespace neuro::ui {
#ifdef _WIN32
namespace {

// Only the stable NVML C ABI used below. nvmlDeviceGetMemoryInfo (no _v2)
// expects the original three-counter layout, without a version field.
struct DeviceHandle;
using Device = DeviceHandle*;
struct Utilization { unsigned gpu, memory; };
struct Memory { unsigned long long total, free, used; };
using Lifecycle = int (__cdecl*)();
using FindDevice = int (__cdecl*)(const char*, Device*);
using ReadUtilization = int (__cdecl*)(Device, Utilization*);
using ReadTemperature = int (__cdecl*)(Device, int, unsigned*);
using ReadPower = int (__cdecl*)(Device, unsigned*);
using ReadLimits = int (__cdecl*)(Device, unsigned*, unsigned*);
using ReadMemory = int (__cdecl*)(Device, Memory*);

struct Nvml {
    HMODULE library = nullptr;
    Lifecycle shutdown = nullptr;
    FindDevice find = nullptr;
    ReadUtilization utilization = nullptr;
    ReadTemperature temperature = nullptr;
    ReadPower power = nullptr;
    ReadLimits limits = nullptr;
    ReadMemory memory = nullptr;

    template<class Fn>
    Fn symbol(const char* name) const noexcept {
        return reinterpret_cast<Fn>(GetProcAddress(library, name));
    }

    Nvml() noexcept {
        constexpr wchar_t suffix[] = L"\\nvml.dll";
        wchar_t path[MAX_PATH + sizeof(suffix) / sizeof(wchar_t)]{};
        const auto n = GetSystemDirectoryW(path, MAX_PATH);
        if (!n || n >= MAX_PATH) return;
        std::memcpy(path + n, suffix, sizeof(suffix));
        // Use the absolute system path and restrict dependency lookup too.
        library = LoadLibraryExW(path, nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!library) return;
        const auto init = symbol<Lifecycle>("nvmlInit_v2");
        const auto stop = symbol<Lifecycle>("nvmlShutdown");
        const auto lookup = symbol<FindDevice>("nvmlDeviceGetHandleByPciBusId_v2");
        if (!init || !stop || !lookup || init() != 0) return;
        shutdown = stop;
        find = lookup;
        utilization = symbol<ReadUtilization>("nvmlDeviceGetUtilizationRates");
        temperature = symbol<ReadTemperature>("nvmlDeviceGetTemperature");
        power = symbol<ReadPower>("nvmlDeviceGetPowerUsage");
        limits = symbol<ReadLimits>("nvmlDeviceGetPowerManagementLimitConstraints");
        memory = symbol<ReadMemory>("nvmlDeviceGetMemoryInfo");
    }
    Nvml(const Nvml&) = delete;
    Nvml& operator=(const Nvml&) = delete;
    ~Nvml() {
        if (shutdown) shutdown();
        if (library) FreeLibrary(library);
    }
};
} // namespace

GpuMetrics gpu_metrics(const std::string& pci_bus_id) noexcept {
    GpuMetrics result;
    if (pci_bus_id.empty() || pci_bus_id.find('\0') != std::string::npos) return result;
    static const Nvml api;
    Device device = nullptr;
    if (!api.find || api.find(pci_bus_id.c_str(), &device) != 0 || !device) return result;

    Utilization usage{};
    if (api.utilization && api.utilization(device, &usage) == 0 && usage.gpu <= 100)
        result.utilization = static_cast<int>(usage.gpu);
    unsigned degrees = 0;
    constexpr int gpu_sensor = 0;
    if (api.temperature && api.temperature(device, gpu_sensor, &degrees) == 0 && degrees <= INT_MAX)
        result.temperature = static_cast<int>(degrees);
    unsigned milliwatts = 0;
    if (api.power && api.power(device, &milliwatts) == 0 && milliwatts != UINT_MAX) {
        unsigned low = 0, high = 0;
        if (!api.limits || api.limits(device, &low, &high) != 0 || high < low || high == UINT_MAX)
            high = 0;
        result.watts = power_watts(milliwatts, high);
    }
    Memory info{};
    if (api.memory && api.memory(device, &info) == 0 && info.total && (info.total >> 20) <= INT_MAX) {
        result.total_mib = static_cast<int>(info.total >> 20);
        if (info.used <= info.total) result.used_mib = static_cast<int>(info.used >> 20);
    }
    return result;
}
#else
GpuMetrics gpu_metrics(const std::string&) noexcept { return {}; }
#endif

} // namespace neuro::ui
