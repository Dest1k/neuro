# SPDX-License-Identifier: MIT
"""vLLM stat_logger_plugins entry point for the isolated BRIDGE244 prototype."""
import os

from vllm.v1.metrics.loggers import StatLoggerBase
from bridge244 import SnapshotAdapter


class BridgeStatLogger(StatLoggerBase):
    def __init__(self, vllm_config, engine_index=0):
        del vllm_config
        channel = os.environ.get("NEURO_BRIDGE244_CHANNEL")
        if channel is None:
            raise ValueError("NEURO_BRIDGE244_CHANNEL is required")
        generation = int(os.environ.get("NEURO_BRIDGE244_GENERATION", "0"), 0)
        self._adapter = SnapshotAdapter(channel, generation, engine_index=engine_index)

    def record(self, scheduler_stats, iteration_stats, mm_cache_stats=None, engine_idx=0):
        del mm_cache_stats
        self._adapter.record(scheduler_stats, iteration_stats, engine_idx=engine_idx)

    def log_engine_initialized(self):
        pass

    def close(self):
        self._adapter.close()
