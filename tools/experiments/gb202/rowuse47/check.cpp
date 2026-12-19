// SPDX-License-Identifier: MIT
#include "common.hpp"
using namespace rowuse;
#ifdef NEURO_ROWUSE47
// Count only the real generator. The timing binary has no interception.
static unsigned fills;
extern "C" int __real_pearl_fill_random_a_row(const uint8_t*, int, int, int, int8_t*, int*);
extern "C" int __wrap_pearl_fill_random_a_row(const uint8_t* s, int n, int m, int k,
                                              int8_t* a, int* row) {
    ++fills;
    return __real_pearl_fill_random_a_row(s, n, m, k, a, row);
}
static Buffer scratch(rows * width);
static void cleared(const RowForecast& f) {
    check(!f.valid && f.row == -1 && !f.key.ticket && !f.key.stamp &&
          f.row_bytes == RowForecast{}.row_bytes && f.row_seed == Digest{});
}
#endif
namespace {
template<class T> void scalar(const T& n) {
    std::cout.write(reinterpret_cast<const char*>(&n), sizeof n);
}
template<class T> void bytes(const T& v) {
    scalar(v.size());
    if (!v.empty()) std::cout.write(reinterpret_cast<const char*>(v.data()),
                                    v.size() * sizeof(v[0]));
}
void record(const PreparedInput& a) {
    scalar(a.signal_stamp);
    scalar(a.signal_attempt);
    scalar(a.changed_row);
    bytes(a.mutation_rows);
    bytes(a.signal_a);
    bytes(a.signal_bt);
    bytes(a.job_key);
    bytes(a.row_seed);
    bytes(a.commitment_a);
    bytes(a.commitment_b);
    bytes(a.a_noise_seed);
    bytes(a.b_noise_seed);
    const auto& n = a.noisy;
    scalar(n.shape.rows);
    scalar(n.shape.cols);
    scalar(n.bt_resident_stamp);
    check(n.a.empty() && n.bt.empty() && n.signal_a.empty() && n.signal_rows.empty() &&
          !n.device_fuse_a && !n.device_jackpot && !n.signal_stamp && !n.signal_attempt &&
          n.changed_row == -1 && n.a_noise_seed == Digest{} &&
          n.a_noise_label == Digest{} && n.jackpot_bound == Digest{});
}
void panel(PreparedInput a) {
    const auto p = materialize_proof_panel(a, a.changed_row / 8 * 8, cols - 16);
    check(p.shape.rows == 16 && p.shape.cols == 16 && a.signal_a.size() == rows * width);
    bytes(p.a);
    bytes(p.bt);
}
void series(int id) {
    auto r = initial(id);
    auto prev = prepare_zero_b(r);
    record(prev);
    for (unsigned i = 1; i < max_attempts; ++i) {
#ifdef NEURO_ROWUSE47
        RowForecast f;
        fills = 0;
        check(f.prepare(r, prev.signal_stamp, ticket, scratch) && fills == 1);
#endif
        if (i == 1 || i == 63) panel(prev);
        r.attempt_index = i;
        unsigned controls = 0;
#ifdef NEURO_ROWUSE47
        fills = 0;
        auto next = prepare_zero_b_forecast(r, [&] {
            ++controls;
            check(f.valid == (controls == 1));
        }, f, ticket);
        check(fills == 0);
        cleared(f);
#else
        auto next = prepare_zero_b(r, [&] { ++controls; });
#endif
        check(controls >= 2 && next.signal_stamp == prev.signal_stamp &&
              next.signal_attempt == i && next.signal_a.size() == width);
        scalar(controls);
        record(next);
        if (i == 1 || i == 63) {
            panel(next);
            bool rejected = false;
            try { panel(prev); } catch (const std::invalid_argument&) { rejected = true; }
            check(rejected);
        }
        prev = std::move(next);
    }
    Buffer a;
    copy_cached_signal(prev.signal_stamp, prev.signal_attempt, a);
    bytes(a);
}

// Cases 0..7 are one-step misses. A skip, repeat and seed change follow.
void fallback(int id) {
    auto r = initial(64 + id);
    auto prev = prepare_zero_b(r);
#ifdef NEURO_ROWUSE47
    RowForecast f;
    check(f.prepare(r, prev.signal_stamp, ticket, scratch));
    auto key = ticket;
    switch (id) {
        case 0: key = 0; break;
        case 1: ++key; break;
        case 2: ++f.key.stamp; break;
        case 3: ++f.key.shape.cols; break;
        case 4: ++f.key.attempt_index; break;
        case 5: ++f.key.header[0]; break;
        case 6: f.row = rows; break;
        case 7: f.valid = false; break;
        case 8: ++f.key.attempt_index; break;
    }
    fills = 0;
#else
    (void)prev;
#endif
    r.attempt_index = id == 8 ? 2 : id == 9 ? 0 : 1;
    if (id == 10) ++r.seed[1];
#ifdef NEURO_ROWUSE47
    auto a = prepare_zero_b_forecast(r, {}, f, key);
    check(fills == (id == 8 || id == 10 ? 2u : id == 9 ? 0u : 1u));
    cleared(f);
#else
    auto a = prepare_zero_b(r);
#endif
    record(a);
    ++r.attempt_index;
#ifdef NEURO_ROWUSE47
    fills = 0;
    auto b = prepare_zero_b_forecast(r, {}, f, ticket);
    check(fills == 1);
    cleared(f);
#else
    auto b = prepare_zero_b(r);
#endif
    record(b);
}
struct Stop {};
void interrupt(int at) {
    auto r = initial(96 + at);
    auto prev = prepare_zero_b(r);
#ifdef NEURO_ROWUSE47
    RowForecast f;
    check(f.prepare(r, prev.signal_stamp, ticket, scratch));
    fills = 0;
#endif
    ++r.attempt_index;
    if (at == 0) r.header.clear();
    int n = 0;
    auto control = [&] { if (++n == at) throw Stop{}; };
    bool caught = false;
    try {
#ifdef NEURO_ROWUSE47
        prepare_zero_b_forecast(r, control, f, ticket);
#else
        prepare_zero_b(r, control);
#endif
    } catch (const Stop&) { caught = at > 0 && n == at; }
      catch (const std::invalid_argument&) { caught = at == 0; }
    check(caught);
#ifdef NEURO_ROWUSE47
    cleared(f);
    check(fills == 0);
#endif
    r.header = initial(0).header;
    if (at < 2) panel(prev);
    auto now = prepare_zero_b(r);
    record(now);
    panel(now);
}
}
int main() {
    std::cout.exceptions(std::ios::failbit | std::ios::badbit);
    for (int id = 0; id < 4; ++id) series(id);
    for (int id = 0; id < 11; ++id) fallback(id);
    for (int at = 0; at < 3; ++at) interrupt(at);
}
