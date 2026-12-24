#ifndef COLDMAP364_COST_HPP
#define COLDMAP364_COST_HPP

#include <array>
#include <cstdint>
#include <limits>

struct Cold364 {
    void mark(unsigned stage, std::int64_t ns) noexcept
    {
        if (failed_) {
            return;
        }
        if (stage > 5u || stage != next_) {
            failed_ = true;
            return;
        }
        if (ns < 0) {
            failed_ = true;
            return;
        }
        if (stage != 0u && ns < t_[stage - 1u]) {
            failed_ = true;
            return;
        }
        if (stage == 2u) {
            if (have_service_ && service_end_ > ns) {
                failed_ = true;
                return;
            }
            if (service_sum_ > ns - t_[1]) {
                failed_ = true;
                return;
            }
        }
        t_[stage] = ns;
        next_ = stage + 1u;
    }

    void service(std::int64_t enter, std::int64_t leave) noexcept
    {
        if (failed_) {
            return;
        }
        if (next_ != 2u) {
            failed_ = true;
            return;
        }
        if (enter < 0 || leave < enter) {
            failed_ = true;
            return;
        }
        if (enter < t_[1]) {
            failed_ = true;
            return;
        }
        if (have_service_ && enter < service_end_) {
            failed_ = true;
            return;
        }

        const std::int64_t duration = leave - enter;
        if (service_sum_ >
            std::numeric_limits<std::int64_t>::max() - duration) {
            failed_ = true;
            return;
        }
        service_sum_ += duration;
        service_end_ = leave;
        have_service_ = true;
    }

    bool finish(std::array<std::int64_t, 6>& out) const noexcept
    {
        if (failed_ || next_ != 6u) {
            return false;
        }

        const std::int64_t prepare_total = t_[2] - t_[1];
        if (service_sum_ > prepare_total) {
            return false;
        }
        if (have_service_ && service_end_ > t_[2]) {
            return false;
        }

        out = std::array<std::int64_t, 6>{
            t_[1] - t_[0],
            prepare_total - service_sum_,
            service_sum_,
            t_[3] - t_[2],
            t_[4] - t_[3],
            t_[5] - t_[4]
        };
        return true;
    }

private:
    std::array<std::int64_t, 6> t_{};
    std::int64_t service_sum_ = 0;
    std::int64_t service_end_ = 0;
    unsigned next_ = 0;
    bool have_service_ = false;
    bool failed_ = false;
};

#endif
