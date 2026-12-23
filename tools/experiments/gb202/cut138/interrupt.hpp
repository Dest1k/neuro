#ifndef CUT138_INTERRUPT_HPP
#define CUT138_INTERRUPT_HPP

#include <stdexcept>

namespace cut138 {

template<class Submit>
unsigned dispatch(unsigned width, unsigned prefix, Submit&& submit) {
    if ((width != 2u && width != 4u && width != 8u && width != 16u)
            || prefix < 1u || prefix >= width) {
        throw std::invalid_argument("cut138: unsupported width or prefix");
    }

    unsigned completed = 0u;
    for (unsigned base = 0u; base < 16u; base += 2u) {
        const unsigned done = submit(base, 2u, 0u);
        if (done != 2u) {
            throw std::runtime_error("cut138: incomplete pair");
        }
        completed += done;
    }

    const unsigned cut_done = submit(16u, width, prefix);
    if (cut_done != prefix) {
        throw std::runtime_error("cut138: incomplete interrupted group");
    }
    completed += cut_done;

    for (unsigned base = 16u + width; base < 64u; base += 2u) {
        const unsigned done = submit(base, 2u, 0u);
        if (done != 2u) {
            throw std::runtime_error("cut138: incomplete recovery pair");
        }
        completed += done;
    }
    return completed;
}

}  // namespace cut138

#endif
