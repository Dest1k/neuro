/* Private pipe, fresh per supervised child. No host protocol. */
#include <limits.h>
#define EVENT_FD 57
#define FRESH_NS 1300000000LL
struct receipt {
    long long channel, child, phase;
    long long first, fourth, inner, wall_c, wall_d;
};
_Static_assert(sizeof(struct receipt) < PIPE_BUF, "atomic transfer required");
