# SPDX-License-Identifier: MIT
"""Fault-isolated lazy observer compatible with startup263.LazyShadowLogger.

Normal failures and unexpected Exception from the adapter factory, record, or
close are contained so inference is not interrupted.  The first terminal
status disables the source permanently; no later record recreates it.
BaseException signals such as KeyboardInterrupt and SystemExit are not caught.
"""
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
            except Exception:
                self.status = "unavailable"
                return False
        try:
            if not self._adapter.record(scheduler_stats, iteration_stats,
                                        engine_idx=engine_idx):
                self.status = "lost"
                return False
        except Exception:
            self.status = "lost"
            return False
        self.published += 1
        self.status = "active"
        return True

    def close(self):
        if self.status == "closed":
            return
        try:
            if self._adapter is not None:
                self._adapter.close()
        except Exception:
            pass
        self.status = "closed"
