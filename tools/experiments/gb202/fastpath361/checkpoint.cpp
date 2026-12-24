// SPDX-License-Identifier: MIT
// A forced replacement between two stale checks. Keep this as a negative control.
#include "step.hpp"
#include <cassert>
#include <functional>
#include <stdexcept>

int main() {
    using Callback = std::function<void(int, int)>;
    int calls = 0;
    bool cancelled = false;
    auto stale = [&] {
        if (++calls == 1) return false; // replacement immediately after unlock
        return cancelled = true;
    };
    Callback empty;
    auto original = [&] {
        if (stale()) return false;
        if (empty) empty(0, 0);
        return !stale();
    };
    assert(!original() && cancelled && calls == 2);
    calls = 0;
    cancelled = false;
    assert(step363(stale, empty, 0, 0) && !cancelled && calls == 1);
    calls = 0;
    int hits = 0;
    Callback replace = [&](int, int) { ++hits; };
    assert(!step363(stale, replace, 0, 0) && cancelled && hits == 1 && calls == 2);
    assert(!step363(stale, replace, 0, 0) && hits == 1);
    Callback error = [](int, int) { throw std::runtime_error("callback"); };
    calls = 0;
    try {
        step363(stale, error, 0, 0);
        assert(false);
    } catch (const std::runtime_error&) {
        assert(calls == 1);
    }
}
