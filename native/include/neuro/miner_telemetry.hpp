// SPDX-License-Identifier: MIT
#pragma once

#include <string>

namespace neuro::ui {

struct GpuMetrics {
    int utilization = -1;
    int temperature = -1;
    int watts = -1;
    int used_mib = -1;
    int total_mib = -1;
};

// Some laptop drivers return implausible power on a power-state change.
// Hide only gross outliers. Do not clamp a reading to the device limit.
constexpr int power_watts(unsigned milliwatts, unsigned maximum_mw) noexcept {
    if (milliwatts > (maximum_mw ? 2ull * maximum_mw : 2000000ull)) return -1;
    return static_cast<int>((milliwatts + 500ull) / 1000);
}

// One read-only sample for the CUDA device's PCI bus ID. Call from the UI
// once per refresh. Each negative value means that metric was unavailable.
GpuMetrics gpu_metrics(const std::string& pci_bus_id) noexcept;

} // namespace neuro::ui
