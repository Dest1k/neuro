#ifndef CUTREAD387_CUT_HPP
#define CUTREAD387_CUT_HPP

#include <atomic>
#include <cstddef>

template <class Next, class Consume>
std::size_t cut387(const std::atomic<bool>& revoked, std::size_t budget,
                   Next&& next, Consume&& consume) noexcept
{
    std::size_t consumed = 0;
    while (consumed < budget) {
        if (revoked.load(std::memory_order_acquire)) {
            break;
        }
        if (!next()) {
            break;
        }
        if (revoked.load(std::memory_order_acquire)) {
            break;
        }
        consume();
        ++consumed;
    }
    return consumed;
}

#endif
