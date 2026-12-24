#ifndef GAPCOST385_GAP_HPP
#define GAPCOST385_GAP_HPP

#include <array>
#include <cstdint>

struct Gap385 {
    bool push(std::int64_t stamp, std::int64_t received,
              std::int64_t count) noexcept
    {
        if (closed_) {
            return false;
        }

        bool ok = stamp > 0 && received > 0 && count > 0 &&
                  stamp <= received;
        if (ok && have_) {
            ok = stamp >= last_stamp_ &&
                 received >= last_received_ &&
                 count > last_count_;
        }
        if (!ok) {
            closed_ = true;
            return false;
        }

        if (!have_) {
            first_ = stamp;
            last_stamp_ = stamp;
            max_gap_ = 0;
            last_received_ = received;
            last_count_ = count;
            have_ = true;
        } else {
            const std::int64_t gap = stamp - last_stamp_;
            if (gap > max_gap_) {
                max_gap_ = gap;
            }
            last_stamp_ = stamp;
            last_received_ = received;
            last_count_ = count;
        }
        return true;
    }

    void close() noexcept
    {
        closed_ = true;
    }

    bool read(std::int64_t now,
              std::array<std::int64_t, 5>& out) const noexcept
    {
        if (closed_ || !have_ || now < last_received_) {
            return false;
        }
        out = std::array<std::int64_t, 5>{
            first_, last_stamp_, max_gap_, last_received_, last_count_
        };
        return true;
    }

private:
    std::int64_t first_ = 0;
    std::int64_t last_stamp_ = 0;
    std::int64_t max_gap_ = 0;
    std::int64_t last_received_ = 0;
    std::int64_t last_count_ = 0;
    bool have_ = false;
    bool closed_ = false;
};

#endif
