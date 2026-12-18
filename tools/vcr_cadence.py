"""Read one decoded vllm-vcr 0.2.5 trace row for diagnostics only."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class TapGroups:
    """One first chunk followed by (gap in ms, tokens in the next chunk)."""
    ttft_ms: float
    first_tokens: int
    steps: tuple[tuple[float, int], ...]


def _ms(value):
    if (type(value) not in (int, float) or not 0 <= value < 2**63
            or not math.isfinite(value)):
        raise ValueError("invalid tap duration")
    return float(value)


def read_vcr_groups(row, *, expected_tokens, expected_groups):
    """Use independent totals for the non-empty chunks of one completed request.

    This narrow reader neither authenticates the row nor reconstructs timestamps.
    It cannot identify a request, detect every loss, or establish per-token ITL.
    """
    if (type(row) is not dict or row.get("finish_reason") not in ("stop", "length")
            or type(expected_tokens) is not int or type(expected_groups) is not int
            or not 1 <= expected_groups <= expected_tokens < 2**63
            or type(row.get("output_tokens")) is not int
            or row["output_tokens"] != expected_tokens or row.get("itl_summary") is not None):
        raise ValueError("expected a complete tap record and independent totals")

    gaps = row.get("itl_ms", [])
    if type(gaps) is not list or len(gaps) != expected_groups - 1:
        raise ValueError("missing or inconsistent gap series")
    if expected_tokens > 1 and not gaps:
        # The tap can omit the series for a single burst, but the upstream
        # validator rejects such a multi-token record without a summary.
        raise ValueError("no per-chunk series for multi-token output")

    sizes = row.get("itl_tokens")
    if "itl_tokens" not in row:
        sizes = [1] * len(gaps)  # v0.2.5 omits an all-ones vector
    if (type(sizes) is not list or len(sizes) != len(gaps)
            or any(type(n) is not int or not 1 <= n < 2**32 for n in sizes)):
        raise ValueError("invalid group sizes")
    first = expected_tokens - sum(sizes)
    if first < 1:
        raise ValueError("missing first group")
    return TapGroups(_ms(row.get("ttft_ms")), first,
                     tuple((_ms(ms), n) for ms, n in zip(gaps, sizes)))
