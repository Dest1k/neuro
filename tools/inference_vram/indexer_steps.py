"""An offline shape check, not a simulator of the caching allocator.

Only a single unsharded, dense, contiguous FP32 score matrix is modelled.
Each tuple represents one observed *change*, not an inferred per-layer log.
"""
from dataclasses import dataclass

MIB = 1 << 20
BATCH = 4096
# Increases of the running high-water mark derived from NVML on C, MiB.
OBSERVED = {
    32768: (192, 224, 252),
    65536: (256, 288, 320, 352, 384, 416, 448, 480, 504),
}


@dataclass(frozen=True)
class Shape:
    end: int
    queries: int
    columns: int

    @property
    def size(self):
        return 4 * self.columns * self.queries

    @property
    def token_to_seq_bytes(self):
        # One int32 vector per nonempty slice, including skipped KV gathers.
        return 4 * self.columns

    @property
    def segment_mib(self):
        # Hypothesis for a fresh large block. Ignore the small-block pools.
        if self.size < 10 * MIB:
            return None
        return 2 * ((self.size + 2 * MIB - 1) // (2 * MIB))


def query_slices(end, rows, cap_mib=512, ratio=2):
    """One request at a fixed context length, without sharding or pipeline overrides."""
    if (any(type(x) is not int or x <= 0 for x in (end, rows, cap_mib, ratio))
            or end > 1048576 or rows > min(BATCH, end)):
        raise ValueError("invalid step inputs")
    n = end // ratio
    if not n:
        return
    chunk = max(1, (cap_mib * MIB // 4) // n)
    for offset in range(0, rows, chunk):
        yield Shape(end, min(chunk, rows - offset), n)


def shapes(budget, cap_mib=512, ratio=2):
    """Full prefill steps with 64 tokens held back. No bounded replay."""
    if (any(type(x) is not int or x <= 0 for x in (budget, cap_mib, ratio))
            or not 64 < budget <= 1048576):
        raise ValueError("invalid shape inputs")
    for start in range(0, budget - 64, BATCH):
        end = min(start + BATCH, budget - 64)
        yield from query_slices(end, end - start, cap_mib, ratio)


def compare(budget, cap_mib=512):
    """Align the observed tail by length. Earlier allocations are unknown."""
    observed = OBSERVED[budget]
    expected = list(shapes(budget, cap_mib))[-len(observed):]
    return tuple((o, item.segment_mib, item.end, item.queries, item.columns)
                 for o, item in zip(observed, expected))


if __name__ == "__main__":
    for length in OBSERVED:
        rows = compare(length)
        print("budget", length, "ratio 2, observed MiB", sum(OBSERVED[length]))
        print("observed / model MiB / prefix / M / N")
        for row in rows:
            print(*row)
        print("Model only, final step at L =", length - 64)
        for ratio, m in ((2, 4032), (1, 4032), (1, 128)):
            for cap in (512, 256):
                last = list(query_slices(length - 64, m, cap, ratio))
                print("ratio", ratio, "M", m, "cap MiB", cap,
                      "query rows", [s.queries for s in last],
                      "rounded MiB", [s.segment_mib for s in last],
                      "token_to_seq bytes", sum(s.token_to_seq_bytes for s in last))
