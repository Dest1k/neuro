"""One dense, unsharded DSV4.1 prefill request on SM120. No GPU access.

Report split sizes, parallel metadata storage and the patched decode floor.
Logical sizes only. No inference about allocator rounding or peak residency.
"""
from dataclasses import dataclass

MIB = 1 << 20
CONTEXT = 1 << 20
BATCH = 4096
MAX_SEQS = 10
DRAFTS = 5
OUTPUT = 64
CAPS = (512, 256, 128, 64)


@dataclass(frozen=True)
class Plan:
    columns: int
    queries: tuple[int, ...]

    @property
    def metadata_bytes(self):
        # One int32 token_to_seq array per fragment of this request plan.
        return 4 * self.columns * len(self.queries)

    @property
    def matrix_bytes(self):
        return tuple(4 * self.columns * m for m in self.queries)

    @property
    def adjacent_bytes(self):
        """Largest neighboring pair if the previous output survives until reassignment."""
        values = self.matrix_bytes
        return max((a + b for a, b in zip((0,) + values, values)), default=0)


def plan(length, rows, ratio, cap):
    if (any(type(x) is not int for x in (length, rows, ratio, cap))
            or ratio not in (1, 2) or cap not in CAPS
            or not 1 <= rows <= min(length, BATCH) or length > CONTEXT):
        raise ValueError("outside the experiment")
    columns = length // ratio
    if not columns:
        return Plan(0, ())
    limit = cap * MIB // (4 * columns)
    return Plan(columns, tuple(min(limit, rows - i) for i in range(0, rows, limit)))


def profile_bytes(ratio, cap):
    """SM120 part of the upstream profile with a current vLLM config."""
    if type(ratio) is not int or ratio not in (1, 2) or type(cap) is not int or cap not in CAPS:
        raise ValueError("outside the experiment")
    width = CONTEXT // ratio
    aligned = (width + 255) // 256 * 256
    return max(cap * MIB, min(MAX_SEQS, BATCH) * (1 + DRAFTS) * aligned * 4)


def cases():
    for cap in CAPS:
        for window in (8192, 16384, 32768, 65536, 131072, 262144, 524288, CONTEXT):
            end = window - OUTPUT
            full = tuple(plan(end, BATCH - OUTPUT, r, cap) for r in (1, 2))
            replay = plan(end, 128, 1, cap)
            yield cap, window, *full, replay


if __name__ == "__main__":
    print("cap_MiB window_tokens chunks_r1 chunks_r2 token_to_seq_MiB "
          "extra_replay_chunks extra_replay_MiB adjacent_r2_MiB dummy_r1_MiB dummy_r2_MiB")
    for cap, window, a, b, replay in cases():
        print(cap, window, len(a.queries), len(b.queries),
              round((a.metadata_bytes + b.metadata_bytes) / MIB, 3),
              len(replay.queries), round(replay.metadata_bytes / MIB, 3),
              round(b.adjacent_bytes / MIB, 3),
              profile_bytes(1, cap) // MIB, profile_bytes(2, cap) // MIB)
