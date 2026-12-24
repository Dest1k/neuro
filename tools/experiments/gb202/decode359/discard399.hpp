#ifndef DISCARD399_DISCARD_HPP
#define DISCARD399_DISCARD_HPP

#include <atomic>
#include <cstddef>

struct Counts399 {
    std::size_t consumed = 0;
    std::size_t discarded = 0;
};

template <class Next, class Consume>
inline Counts399 discard399(const std::atomic<bool>& revoked,
                            std::size_t budget,
                            Next&& next, Consume&& consume) noexcept
{
    Counts399 counts;
    while (counts.consumed < budget) {
        if (revoked.load(std::memory_order_acquire)) {
            break;
        }
        if (!next()) {
            break;
        }
        if (revoked.load(std::memory_order_acquire)) {
            ++counts.discarded;
            break;
        }
        consume();
        ++counts.consumed;
    }
    return counts;
}

#endif
