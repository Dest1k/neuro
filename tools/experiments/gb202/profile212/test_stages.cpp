// SPDX-License-Identifier: MIT
#include "stages.hpp"
#include <cassert>
#include <limits>
#include <thread>
#include <type_traits>

int main() {
    using namespace profile212;
    static_assert(!std::is_copy_constructible_v<Scope> && !std::is_move_constructible_v<Scope>);
    Bin b;
    b.add(10);
    b.add(3);
    assert(b.calls == 2 && b.total_ns == 13 && b.max_ns == 10 && !b.overflow);
    constexpr auto max = std::numeric_limits<std::uint64_t>::max();
    b.calls = max;
    b.add(max);
    assert(b.overflow && b.calls == max && b.total_ns == max && b.max_ns == max);
    Window w;
    w.anchor = 1;
    w.begin(12000000000ULL);
    assert(current == &scratch);
    w.begin(12000000001ULL);
    std::thread network([] { PROFILE212_SCOPE(rewrite); });
    { PROFILE212_SCOPE(loop);
      { PROFILE212_SCOPE(run_batch);
        { PROFILE212_SCOPE(batch_enqueue); }
        { PROFILE212_SCOPE(batch_sync); }
      }
      w.complete(1, 61440);
    }
    network.join();
    w.end(12010000001ULL);
    w.begin(68000000001ULL);
    assert(current == &scratch);
    assert(!w.stats.rewrite.calls && w.stats.loop.calls == 1 && w.stats.tiles == 61440);
    assert(w.stats.first == 12000000001ULL && w.stats.last == 12010000001ULL);
    w.stats.print();
}
