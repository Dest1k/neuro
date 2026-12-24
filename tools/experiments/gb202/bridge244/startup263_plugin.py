# SPDX-License-Identifier: MIT
"""Separate lazy vLLM stat logger for the isolated STARTUP263 prototype."""
import os

from vllm.v1.metrics.loggers import StatLoggerBase
from startup263 import LazyShadowLogger


class Startup263StatLogger(StatLoggerBase):
    def __init__(self, vllm_config, engine_index=0):
        del vllm_config
        channel = os.environ.get("NEURO_BRIDGE244_CHANNEL")
        raw_generation = os.environ.get("NEURO_BRIDGE244_GENERATION", "0")
        try:
            generation = int(raw_generation, 0)
        except (TypeError, ValueError):
            generation = None
        self.observer = LazyShadowLogger(channel, generation, engine_index=engine_index)

    def record(self, scheduler_stats, iteration_stats, mm_cache_stats=None, engine_idx=0):
        del mm_cache_stats
        return self.observer.record(scheduler_stats, iteration_stats, engine_idx=engine_idx)

    def log_engine_initialized(self):
        pass

    def close(self):
        self.observer.close()
