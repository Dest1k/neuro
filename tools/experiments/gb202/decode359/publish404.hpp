#ifndef PUBLISH404_PUBLISH_HPP
#define PUBLISH404_PUBLISH_HPP

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <utility>

class Counter404 {
public:
    Counter404() noexcept = default;

    bool publish(std::size_t consumed, std::size_t discarded) noexcept
    {
        if (consumed == 0 && discarded == 0) {
            return true;
        }

        const std::size_t max32 =
            static_cast<std::size_t>(std::numeric_limits<std::uint32_t>::max());
        if (consumed > max32 - static_cast<std::size_t>(consumed_) ||
            discarded > max32 - static_cast<std::size_t>(discarded_)) {
            return false;
        }

        const std::uint32_t new_consumed =
            consumed_ + static_cast<std::uint32_t>(consumed);
        const std::uint32_t new_discarded =
            discarded_ + static_cast<std::uint32_t>(discarded);

        consumed_ = new_consumed;
        discarded_ = new_discarded;

        const std::uint64_t packed =
            (static_cast<std::uint64_t>(new_discarded) << 32) |
            static_cast<std::uint64_t>(new_consumed);
        packed_.store(packed, std::memory_order_release);
        return true;
    }

    std::pair<std::uint32_t, std::uint32_t> read() const noexcept
    {
        const std::uint64_t packed =
            packed_.load(std::memory_order_acquire);
        return {
            static_cast<std::uint32_t>(packed),
            static_cast<std::uint32_t>(packed >> 32)
        };
    }

private:
    static_assert(std::atomic<std::uint64_t>::is_always_lock_free,
                  "Counter404 requires lock-free 64-bit atomics");

    std::atomic<std::uint64_t> packed_{0};
    std::uint32_t consumed_ = 0;
    std::uint32_t discarded_ = 0;
};

#endif
