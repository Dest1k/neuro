// SPDX-License-Identifier: MIT
// One-row forecast only. No cache, thread, admission, reservation or live-data use.
struct RowForecastKey {
    std::uint64_t stamp = 0;
    std::uint64_t ticket = 0;
    fullk::Shape shape{};
    std::array<std::uint8_t, header_bytes> header{};
    std::array<std::uint8_t, attempt_seed_bytes> seed{};
    int cert_version = 0;
    int tile_rows = 0;
    int tile_cols = 0;
    std::uint32_t attempt_index = 0;  // expected next attempt
    bool defer_a_noise = false;
    bool narrow_deferred = false;
};

struct RowForecast {
    bool valid = false;
    int row = -1;
    Digest row_seed{};
    std::array<std::int8_t, fullk::inner> row_bytes{};
    RowForecastKey key{};

    // Resets the old result before every attempt. Any failure leaves this invalid.
    bool prepare(const Request& current, std::uint64_t stamp, std::uint64_t ticket,
                 std::vector<std::int8_t>& scratch) noexcept {
        *this = RowForecast{};
        if (!stamp || !ticket || current.shape.rows != 1536 ||
            current.shape.cols != 5120 || !fullk::valid_panel(current.shape) ||
            !fullk::compact_panel(current.shape) || current.cert_version != 3 ||
            current.tile_rows != fullk::hash_rows ||
            current.tile_cols != fullk::hash_cols || !current.defer_a_noise ||
            !current.narrow_deferred ||
            current.attempt_index >= max_attempts - 1 ||
            current.header.size() != static_cast<std::size_t>(header_bytes) ||
            current.seed.size() != static_cast<std::size_t>(attempt_seed_bytes) ||
            scratch.size() != static_cast<std::size_t>(1536) * fullk::inner)
            return false;

        try {
            RowForecast result;
            result.key.stamp = stamp;
            result.key.ticket = ticket;
            result.key.shape = current.shape;
            std::copy(current.header.begin(), current.header.end(),
                      result.key.header.begin());
            std::copy(current.seed.begin(), current.seed.end(),
                      result.key.seed.begin());
            result.key.cert_version = current.cert_version;
            result.key.tile_rows = current.tile_rows;
            result.key.tile_cols = current.tile_cols;
            result.key.attempt_index = current.attempt_index + 1;
            result.key.defer_a_noise = current.defer_a_noise;
            result.key.narrow_deferred = current.narrow_deferred;

            result.row_seed = derive_row_seed(current.seed, current.attempt_index + 1);
            int row = -1;
            if (pearl_fill_random_a_row(result.row_seed.data(), attempt_seed_bytes,
                                        1536, fullk::inner, scratch.data(), &row) != 0 ||
                row < 0 || row >= 1536)
                return false;
            result.row = row;
            const std::size_t offset =
                static_cast<std::size_t>(row) * static_cast<std::size_t>(fullk::inner);
            const auto* bytes = scratch.data() + offset;
            std::copy(bytes, bytes + fullk::inner, result.row_bytes.begin());
            result.valid = true;
            *this = result;
            return true;
        } catch (...) {
            *this = RowForecast{};
            return false;
        }
    }
};

// Pure strict binding check; true only for the exact next Request epoch.
inline bool row_forecast_matches(const RowForecast& forecast,
                                 const Request& next, std::uint64_t stamp,
                                 std::uint64_t ticket) noexcept {
    if (!forecast.valid || !stamp || !ticket || forecast.row < 0 ||
        forecast.row >= 1536)
        return false;
    const auto& key = forecast.key;
    if (key.stamp != stamp || key.ticket != ticket || key.attempt_index == 0 ||
        key.attempt_index >= max_attempts ||
        next.attempt_index != key.attempt_index || next.shape.rows != 1536 ||
        next.shape.cols != 5120 || !fullk::valid_panel(next.shape) ||
        !fullk::compact_panel(next.shape) || next.cert_version != 3 ||
        next.tile_rows != fullk::hash_rows ||
        next.tile_cols != fullk::hash_cols || !next.defer_a_noise ||
        !next.narrow_deferred ||
        next.header.size() != static_cast<std::size_t>(header_bytes) ||
        next.seed.size() != static_cast<std::size_t>(attempt_seed_bytes))
        return false;
    if (key.shape.rows != next.shape.rows || key.shape.cols != next.shape.cols ||
        key.cert_version != next.cert_version || key.tile_rows != next.tile_rows ||
        key.tile_cols != next.tile_cols ||
        key.defer_a_noise != next.defer_a_noise ||
        key.narrow_deferred != next.narrow_deferred)
        return false;
    return std::equal(key.header.begin(), key.header.end(), next.header.begin()) &&
           std::equal(key.seed.begin(), key.seed.end(), next.seed.begin());
}
