// SPDX-License-Identifier: MIT
// Both producers use the same donor, scratch and physical row. No simulated clock.
#include "../rowuse47/common.hpp"
#include <chrono>
namespace neuro::pearl::baseline {
#include "../rowprep35/row.inc"
}
using namespace rowuse;
namespace {
template<class Forecast>
std::int64_t predict(Forecast& f, const Request& r, Buffer& scratch) {
    using Clock = std::chrono::steady_clock;
    const auto start = Clock::now();
    const bool ok = f.prepare(r, 1, ticket, scratch);
    const auto elapsed = Clock::now() - start;
    check(ok && f.valid);
    return std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count();
}
void invalidation(Buffer& scratch) {
    auto r = initial(0), next = r;
    ++next.attempt_index;
    RowForecast f;
    check(!row_forecast_matches(f, next, 1, ticket));
    for (int i = 0; i < 4; ++i) {
        check(f.prepare(r, 1, ticket, scratch));
        const auto bytes = f.row_bytes;
        std::fill_n(scratch.data() + f.row * width, width, std::int8_t{0});
        check(f.row_bytes == bytes && row_forecast_matches(f, next, 1, ticket));
        auto bad = r;
        if (i == 0) bad.attempt_index = max_attempts - 1;
        if (i == 1) bad.header.clear();
        check(!f.prepare(bad, i == 2 ? 0 : 1, i == 3 ? 0 : ticket, scratch));
        check(!f.valid && !row_forecast_matches(f, next, 1, ticket));
    }
}
}
int main() {
    Buffer scratch(rows * width);
    invalidation(scratch);
    baseline::RowForecast a;
    RowForecast b;
    std::cout << "series,attempt,order,base_ns,inplace_ns\n";
    for (int id = 0; id < 40; ++id) {
        auto r = initial(id);
        for (; r.attempt_index + 1 < max_attempts; ++r.attempt_index) {
            const bool ab = ((id + r.attempt_index) % 2 == 0);
            const auto first = ab ? predict(a, r, scratch) : predict(b, r, scratch);
            const auto second = ab ? predict(b, r, scratch) : predict(a, r, scratch);
            auto next = r;
            ++next.attempt_index;
            check(a.row == b.row && a.row_seed == b.row_seed && a.row_bytes == b.row_bytes &&
                  baseline::row_forecast_matches(a, next, 1, ticket) &&
                  row_forecast_matches(b, next, 1, ticket));
            if (id >= 4)
                std::cout << id - 4 << ',' << next.attempt_index << ',' << (ab ? "AB" : "BA")
                          << ',' << (ab ? first : second) << ',' << (ab ? second : first) << '\n';
        }
    }
    return std::cout.flush() ? 0 : 1;
}
