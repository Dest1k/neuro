# SPDX-License-Identifier: MIT
"""Deterministic dispatch model for ARCH56. It is not a GPU performance oracle."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Batch:
    first: int
    last: int
    start_us: int
    end_us: int


class UnknownOutcome(RuntimeError):
    pass


class AdaptiveDispatch:
    def __init__(self, *, batch_limit=32, total=128, per_attempt_us=114.832,
                 series_boundary_us=2420.842):
        if not 1 <= batch_limit <= 32 or total < 0:
            raise ValueError("invalid dispatch bounds")
        self.batch_limit = batch_limit
        self.total = total
        self.per_attempt_us = per_attempt_us
        self.series_boundary_us = series_boundary_us
        self.now_us = 0
        self.next_attempt = 0
        self.history = []
        self.boundaries = []
        self.consumed = []
        self.uncertain = set()
        self.yield_pending = False
        self.last_yield_latency_us = None
        self.process_restarts = 0

    def set_batch_limit(self, limit):
        if not 1 <= limit <= 32:
            raise ValueError("invalid batch limit")
        self.batch_limit = limit

    def step(self):
        if self.yield_pending:
            return None
        if self.uncertain:
            raise UnknownOutcome("reconcile consumed attempts before new work")
        if self.next_attempt == self.total:
            return None
        first = self.next_attempt
        count = min(self.batch_limit, 64 - first % 64, self.total - first)
        start = self.now_us
        boundary = self.series_boundary_us if first % 64 == 0 else 0
        if boundary:
            self.boundaries.append(first)
        self.now_us = start + count * self.per_attempt_us + boundary
        self.next_attempt += count
        batch = Batch(first, first + count - 1, start, self.now_us)
        self.history.append(batch)
        self.consumed.extend(range(first, first + count))
        return batch

    def request_yield(self, at_us):
        if at_us < 0 or at_us > self.now_us:
            raise ValueError("yield is outside the observed interval")
        self.yield_pending = True
        if self.history:
            end = self.history[-1].end_us
            start = self.history[-1].start_us
            if start <= at_us <= end:
                self.last_yield_latency_us = end - at_us
            elif at_us < start:
                self.last_yield_latency_us = 0
            else:
                self.last_yield_latency_us = 0
        else:
            self.last_yield_latency_us = 0

    def resume(self):
        self.yield_pending = False

    def fail_unknown(self):
        if not self.history or self.uncertain:
            raise ValueError("no completed batch can become uncertain")
        self.uncertain.update(range(self.history[-1].first, self.history[-1].last + 1))

    def reconcile(self):
        self.uncertain.clear()


def source_extension_points(root):
    engine = (Path(root) / "native/host/miner_engine.cpp").read_text()
    ledger = (Path(root) / "native/host/miner_ledger.cpp").read_text()
    job_header = (Path(root) / "native/include/neuro/mining_job.hpp").read_text()
    cuda = (Path(root) / "native/cuda/mining_cuda.cu").read_text()
    job = (Path(root) / "native/host/mining_job.cpp").read_text()
    return {
        "dynamic_count": "count = std::min({batch_limit" in engine,
        "remaining_series": "pearl::max_attempts - plan.index" in engine,
        "queue_capacity": "queue_cap - queue.size()" in engine,
        "batch_entry": "coordinator.run_batch" in engine,
        "series_close": "plan.index + count == pearl::max_attempts" in engine,
        "fixed_series_encoding": "const auto count = page ? first_unreserved(series) : series.attempts.size();" in ledger,
        "native_limit_32": "inline constexpr std::uint32_t batch_limit = 32;" in job_header,
        "cuda_guard": "count > batch_limit" in cuda,
        "coordinator_guard": "count > batch_limit" in job,
    }
