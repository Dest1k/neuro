#ifndef SLICE142_DISPATCH_HPP
#define SLICE142_DISPATCH_HPP

#include <stdexcept>

namespace slice142 {

struct Batch {
    unsigned done;
    bool hold;
};

struct Progress {
    unsigned next, completed, cancelled;
    bool held;
};

template<class Ready, class Submit>
Progress dispatch(unsigned first, unsigned width, Ready&& ready, Submit&& submit) {
    if (first > 64u
            || (width != 1u && width != 2u && width != 4u
                && width != 8u && width != 16u)) {
        throw std::invalid_argument("slice142: invalid arguments");
    }

    unsigned next = first;
    unsigned completed = 0u;
    unsigned cancelled = 0u;

    while (next < 64u) {
        if (!ready()) {
            return Progress{next, completed, cancelled, true};
        }
        const unsigned remaining = 64u - next;
        const unsigned count = width < remaining ? width : remaining;
        const Batch batch = submit(next, count);
        if (batch.done > count || (batch.done < count && !batch.hold)) {
            throw std::runtime_error("slice142: invalid batch");
        }
        next += count;
        completed += batch.done;
        cancelled += count - batch.done;
        if (batch.hold) {
            return Progress{next, completed, cancelled, true};
        }
    }
    return Progress{next, completed, cancelled, false};
}

}  // namespace slice142

#endif
