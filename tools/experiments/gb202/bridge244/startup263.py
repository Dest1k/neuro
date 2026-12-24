# SPDX-License-Identifier: MIT
"""Lazy observer that keeps frontend available without granting anything."""
from bridge244 import SnapshotAdapter


class LazyShadowLogger:
    def __init__(self, channel, generation, *, engine_index=0,
                 adapter_factory=SnapshotAdapter):
        self.channel = channel
        self.generation = generation
        self.engine_index = engine_index
        self.status = "declared"
        self.attempts = 0
        self.published = 0
        self._adapter = None
        self._adapter_factory = adapter_factory

    def record(self, scheduler_stats, iteration_stats, *, engine_idx=0):
        if self.status in ("unavailable", "invalid_config", "lost", "closed"):
            return False
        if self._adapter is None:
            self.attempts += 1
            try:
                self._adapter = self._adapter_factory(
                    self.channel, self.generation, engine_index=self.engine_index)
            except (ValueError, TypeError):
                self.status = "invalid_config"
                return False
            except OSError:
                self.status = "unavailable"
                return False
        published = self._adapter.record(scheduler_stats, iteration_stats,
                                         engine_idx=engine_idx)
        if not published:
            self.status = "lost"
            return False
        self.published += 1
        self.status = "active"
        return True

    def close(self):
        if self.status == "closed":
            return
        if self._adapter is not None:
            self._adapter.close()
        self.status = "closed"
