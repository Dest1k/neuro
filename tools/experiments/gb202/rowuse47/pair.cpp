// SPDX-License-Identifier: MIT
#include "common.hpp"
#include <chrono>
using namespace rowuse;
namespace {
using Clock = std::chrono::steady_clock;
using Ns = std::chrono::nanoseconds;
struct Sample {
    std::int64_t predict = 0, call = 0;
    PreparedInput output;
};
using Series = std::array<Sample, max_attempts>;
void measure(int id, bool ready, Buffer& scratch, Series& out) {
    auto r = initial(id);
    auto first = prepare_zero_b(r);
    const auto stamp = first.signal_stamp;
    unsigned controls = 0;
    const std::function<void()> control = [&] { ++controls; };
    RowForecast f;
    for (unsigned i = 1; i < max_attempts; ++i) {
        auto& s = out[i];
        if (ready) {
            const auto start = Clock::now();
            const bool ok = f.prepare(r, stamp, ticket, scratch);
            s.predict = std::chrono::duration_cast<Ns>(Clock::now() - start).count();
            check(ok);
        }
        r.attempt_index = i;
        controls = 0;
        const auto start = Clock::now();
        auto a = ready ? prepare_zero_b_forecast(r, control, f, ticket)
                       : prepare_zero_b(r, control);
        s.call = std::chrono::duration_cast<Ns>(Clock::now() - start).count();
        check(controls >= 2 && !f.valid && a.signal_stamp == stamp && a.signal_attempt == i);
        s.output = std::move(a);
    }
}
}
int main() {
    Buffer scratch(rows * width);
    std::cout << "pair,order,attempt,stock_ns,predict_ns,ready_ns\n";
    for (int id = 0; id < 40; ++id) {
        Series a{}, b{};
        const bool ab = id % 2 == 0;
        measure(id, !ab, scratch, ab ? a : b);
        measure(id, ab, scratch, ab ? b : a);
        for (unsigned i = 1; i < max_attempts; ++i) {
            const auto& x = a[i].output;
            const auto& y = b[i].output;
            check(x.signal_stamp != y.signal_stamp && x.signal_a == y.signal_a &&
                  x.mutation_rows == y.mutation_rows && x.changed_row == y.changed_row &&
                  x.row_seed == y.row_seed && x.job_key == y.job_key &&
                  x.commitment_a == y.commitment_a && x.commitment_b == y.commitment_b &&
                  x.a_noise_seed == y.a_noise_seed && x.b_noise_seed == y.b_noise_seed &&
                  x.noisy.bt_resident_stamp == y.noisy.bt_resident_stamp);
            if (id >= 4) std::cout << id-4 << ',' << (ab ? "AB" : "BA") << ',' << i << ','
                                   << a[i].call << ',' << b[i].predict << ',' << b[i].call << '\n';
        }
    }
    return std::cout.flush() ? 0 : 1;
}
