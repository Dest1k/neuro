"""CPU-only duration and transport arithmetic for an isolated STEADY186 copy."""
from dataclasses import dataclass
import json

RANKS = 4
WARMUP_SECONDS = 10
STEADY_SECONDS = 60
NATIVE_MAX_SECONDS = 120
WINDOW_SECONDS = 300
NS = 1_000_000_000
PROGRESS_PERIOD_NS = 50_000_000
PROGRESS_GAP_NS = 200_000_000
OUTPUT_LIMIT_BYTES = 16 * 1024**2
PARENT_STATUS_LIMIT_BYTES = 120_000
PARENT_PACKET_BYTES = 131_072
MAX_RECEIPTS_PER_RANK = 2048
RECEIPT_LIMIT_BYTES = 1024**2
REPLAY_SECONDS_PER_RANK = 300
SINGLE_PROOF_TIMEOUT_SECONDS = 15


@dataclass(frozen=True)
class Limits:
    worker: int
    binary: int
    parent: int

    def __post_init__(self):
        values = (self.worker, self.binary, self.parent)
        if any(type(value) is not int for value in values):
            raise ValueError("integer limits required")
        if not 0 < self.worker < self.binary <= NATIVE_MAX_SECONDS:
            raise ValueError("worker must expire before the native fallback")
        if not self.binary < self.parent <= WINDOW_SECONDS:
            raise ValueError("parent watchdog must remain the outer local fallback")

    def extend(self, seconds):
        if type(seconds) is not int or seconds < 0:
            raise ValueError("invalid extension")
        return Limits(self.worker + seconds, self.binary + seconds, self.parent + seconds)


CURRENT_LIMITS = Limits(36, 40, 46)
CONTINUOUS_SECONDS = WARMUP_SECONDS + STEADY_SECONDS
PROPOSED_LIMITS = CURRENT_LIMITS.extend(CONTINUOUS_SECONDS)


def progress_row_bound(seconds):
    """The native loop sleeps 50 ms between samples; include the immediate row."""
    if type(seconds) is not int or seconds < 0:
        raise ValueError("invalid duration")
    return seconds * (1_000_000_000 // PROGRESS_PERIOD_NS) + 1


def progress_line_limit():
    return len(f"NPROG1 {2**63 - 1} {2**63 - 1} 1000\n".encode("ascii"))


def progress_byte_bound(seconds):
    return progress_row_bound(seconds) * progress_line_limit()


def parent_status_size(receipts=MAX_RECEIPTS_PER_RANK):
    if type(receipts) is not int or not 0 <= receipts <= MAX_RECEIPTS_PER_RANK:
        raise ValueError("invalid receipt count")
    document = dict(pid=2**63 - 1, exit=0, error=None,
                    receipts=[(2**63 - 1, f"proof-{i}.b64") for i in range(1, receipts + 1)])
    return len(json.dumps(document, separators=(",", ":")).encode("ascii"))


def proof_timeout_sum(receipts=MAX_RECEIPTS_PER_RANK):
    if type(receipts) is not int or not 0 <= receipts <= MAX_RECEIPTS_PER_RANK:
        raise ValueError("invalid receipt count")
    return receipts * SINGLE_PROOF_TIMEOUT_SECONDS


def validate_steady_markers(warmup_begin, steady_begin, steady_end, hold_begin):
    values = (warmup_begin, steady_begin, steady_end, hold_begin)
    if any(type(value) is not int or value < 0 for value in values):
        raise ValueError("invalid steady markers")
    if steady_begin - warmup_begin < WARMUP_SECONDS * NS:
        raise ValueError("short warmup")
    if steady_end - steady_begin < STEADY_SECONDS * NS:
        raise ValueError("short steady window")
    if steady_end > hold_begin:
        raise ValueError("control arrived before steady window ended")
    return True


def steady_progress(rows, begin, end):
    """Reference replay predicate for rows already validated in the full phase."""
    if type(begin) is not int or type(end) is not int or not 0 <= begin < end:
        raise ValueError("invalid progress interval")
    selected = [row for row in rows if begin <= row[0] <= end]
    if len(selected) < 2:
        return False
    if any(duty != 1000 for _, _, duty in selected):
        return False
    if any(right[0] <= left[0] or right[1] < left[1]
           for left, right in zip(selected, selected[1:])):
        return False
    edges = [begin, *(stamp for stamp, _, _ in selected), end]
    if max(right - left for left, right in zip(edges, edges[1:])) > PROGRESS_GAP_NS:
        return False
    return selected[-1][1] > selected[0][1]
