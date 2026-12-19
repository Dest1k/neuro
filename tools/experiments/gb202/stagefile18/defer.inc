// SPDX-License-Identifier: MIT
    std::uint64_t armed_forecast = 0;

    void arm_forecast(std::uint64_t group, std::uint32_t from,
                      bool precover_window) noexcept {
        armed_forecast =
            (predict_next && group && !from && !precover_window) ? group : 0;
    }

    void start_forecast(std::uint64_t series_id, std::uint32_t index) {
        if (index != 0 || armed_forecast != series_id) return;
        armed_forecast = 0;
        if (staged) return;
        try {
            staged = forecast(state, path, series_id);
        } catch (...) {
            poisoned = true;
            throw;
        }
    }
