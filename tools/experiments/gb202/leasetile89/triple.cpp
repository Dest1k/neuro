// SPDX-License-Identifier: MIT
// Compare all three miss paths within the same process, balanced by position.
#include "timing.inc"

namespace neuro {
namespace original {
#define NEURO_PACKCACHE85 1
#define NEURO_LEASETILE89 0
#include "original.inc"
#undef NEURO_LEASETILE89
#undef NEURO_PACKCACHE85
}

void run_three() {
    const auto input = prepare(3);
    const auto expected = reference(source(input));
    // O = original 88, A = 89 off, B = 89 on. The pair harness uses base for A.
    constexpr const char* orders[] = {"OAB", "ABO", "BOA", "OBA", "BAO", "AOB"};
    std::cout << "round,order,original_ns,off_ns,on_ns\n";
    for (int i = -6; i < 36; ++i) {
        clear(original::cache());
        clear(base::cache());
        clear(cached::cache());
        const auto* order = orders[(i + 6) % 6];
        long long o = 0, a = 0, b = 0;
        for (auto p = order; *p; ++p) {
            switch (*p) {
            case 'O':
                o = timed<original::Uploads>(original::cache(), original::prepare_bt_upload,
                                             input, expected, false);
                break;
            case 'A':
                a = timed<base::Uploads>(base::cache(), base::prepare_bt_upload,
                                         input, expected, false);
                break;
            case 'B':
                b = timed<cached::Uploads>(cached::cache(), cached::prepare_bt_upload,
                                           input, expected, false);
                break;
            }
        }
        check(o > 0 && a > 0 && b > 0);
        if (i >= 0)
            std::cout << i << ',' << order << ',' << o << ',' << a << ',' << b << '\n';
    }
}
} // namespace neuro

int main() { neuro::run_three(); }
