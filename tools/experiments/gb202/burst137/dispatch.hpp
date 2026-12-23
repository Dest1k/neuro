#ifndef BURST137_DISPATCH_HPP
#define BURST137_DISPATCH_HPP

#include <stdexcept>

namespace burst137 {

template<class Submit>
unsigned dispatch(unsigned width, Submit&& submit) {
    if (width != 1u && width != 2u && width != 4u && width != 8u && width != 16u) {
        throw std::invalid_argument("burst137: unsupported width");
    }

    for (unsigned base = 0u; base < 32u; base += 2u) {
        const unsigned done = submit(base, 2u);
        const unsigned expected = base == 16u ? 1u : 2u;
        if (done != expected) {
            throw std::runtime_error("burst137: uncompleted warmup group");
        }
    }

    unsigned measured = 0u;
    for (unsigned base = 32u; base < 64u; base += width) {
        const unsigned done = submit(base, width);
        if (done != width) {
            throw std::runtime_error("burst137: uncompleted measured group");
        }
        measured += done;
    }
    return measured;
}

}  // namespace burst137

#endif
