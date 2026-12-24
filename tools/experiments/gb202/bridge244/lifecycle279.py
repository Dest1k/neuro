# SPDX-License-Identifier: MIT
"""Execute pinned r43 logger lifecycle on CPU without importing vLLM or a model."""
import __future__
import argparse
import ast
from abc import ABC, abstractmethod
from hashlib import sha256
import importlib.util
import json
import logging
import os
from pathlib import Path
import secrets
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import SnapshotReader, TTL_NS
from callback260 import stats

R43_BASE_COMMIT = "df3bd094aeea829f27baa0a5282830464f601d9f"
R43_LOGGERS_SHA256 = "a17291f044251f1586457b6bd1542f98660724dd07a426d61ce852186b95b9e1"
R43_ASYNC_LLM_SHA256 = "1ae2a81f39dc56f7136ec9aa19aedc4dd2d3f39601228f00a43d2d18687009a9"
GENERATION = 0x279


def _read_verified(path, expected):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"r43 source mismatch: {path}")
    return raw


def _async_shutdown_references_logger(raw):
    tree = ast.parse(raw)
    owner = next(node for node in tree.body
                 if isinstance(node, ast.ClassDef) and node.name == "AsyncLLM")
    shutdown = next(node for node in owner.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "shutdown")
    return any(isinstance(node, ast.Attribute) and node.attr == "logger_manager"
               for node in ast.walk(shutdown))


def _manager_scope(raw):
    tree = ast.parse(raw, filename="r43-loggers.py")
    names = ("StatLoggerBase", "AggregateStatLoggerBase",
             "PerEngineStatLoggerAdapter", "StatLoggerManager")
    definitions = []
    for name in names:
        definitions.append(next(node for node in tree.body
                                if isinstance(node, ast.ClassDef) and node.name == name))
    definitions.append(next(node for node in tree.body
                            if isinstance(node, ast.FunctionDef)
                            and node.name == "load_stat_logger_plugin_factories"))
    module = ast.Module(body=definitions, type_ignores=[])
    code = compile(module, "r43-loggers.py", "exec",
                   flags=__future__.annotations.compiler_flag, dont_inherit=True)
    scope = dict(ABC=ABC, abstractmethod=abstractmethod, logging=logging,
                 logger=SimpleNamespace(
                     isEnabledFor=lambda _level: False,
                     warning=lambda *_args: None))
    exec(code, scope)

    class PrometheusStatLogger:
        def __init__(self, _config, engine_indexes):
            self.engine_indexes = engine_indexes

        def record(self, *_args, **_kwargs):
            pass

        def record_sleep_state(self, *_args):
            pass

        def record_admission_rejection(self, *_args):
            pass

        def log(self):
            pass

        def log_engine_initialized(self):
            pass

    scope["PrometheusStatLogger"] = PrometheusStatLogger
    return scope


def _plugin_class(scope):
    path = Path(__file__).with_name("startup263_plugin.py")
    spec = importlib.util.spec_from_file_location("lifecycle279_plugin", path)
    module = importlib.util.module_from_spec(spec)
    fake = SimpleNamespace(StatLoggerBase=scope["StatLoggerBase"])
    with patch.dict(sys.modules, {"vllm.v1.metrics.loggers": fake}):
        spec.loader.exec_module(module)
    return module.Startup263StatLogger


def _plugin(manager, scope):
    adapter_type = scope["PerEngineStatLoggerAdapter"]
    adapter = next(item for item in manager.stat_loggers if isinstance(item, adapter_type))
    return adapter.per_engine_stat_loggers[0]


def _refresh(now, wall_now):
    now[0] = max(now[0], time.monotonic_ns())
    wall_now[0] = max(wall_now[0], time.time_ns())


def run_probe(loggers_path, async_llm_path):
    loggers_raw = _read_verified(loggers_path, R43_LOGGERS_SHA256)
    async_raw = _read_verified(async_llm_path, R43_ASYNC_LLM_SHA256)
    scope = _manager_scope(loggers_raw)
    plugin_class = _plugin_class(scope)
    scope["STAT_LOGGER_PLUGINS_GROUP"] = "vllm.stat_logger_plugins"
    scope["load_plugins_by_group"] = lambda _group: {"startup263": plugin_class}
    factories = scope["load_stat_logger_plugin_factories"]()
    assert factories == [plugin_class]
    manager_type = scope["StatLoggerManager"]
    heartbeat = [0]

    def record(manager, row, engine_idx=0):
        manager.record(row, row, engine_idx=engine_idx)
        heartbeat[0] += 1

    missing_channel = f"lifecycle279-missing-{secrets.token_hex(8)}"
    with patch.dict(os.environ, {"NEURO_BRIDGE244_CHANNEL": missing_channel,
                                 "NEURO_BRIDGE244_GENERATION": str(GENERATION)}):
        missing = manager_type(SimpleNamespace(), engine_idxs=[0],
            custom_stat_loggers=factories, enable_default_loggers=False)
        missing.log_engine_initialized()
        missing_plugin = _plugin(missing, scope)
        try:
            record(missing, stats())
            record(missing, stats(1))
            cold = dict(status=missing_plugin.observer.status,
                        attempts=missing_plugin.observer.attempts,
                        published=missing_plugin.observer.published)
            assert cold == dict(status="unavailable", attempts=1, published=0), cold
        finally:
            missing_plugin.close()

    channel = f"lifecycle279-{secrets.token_hex(8)}"
    now = [time.monotonic_ns()]
    wall_now = [time.time_ns()]
    reader = SnapshotReader(channel, GENERATION,
        clock=lambda: now[0], wall_clock=lambda: wall_now[0])
    managers = []
    try:
        with patch.dict(os.environ, {"NEURO_BRIDGE244_CHANNEL": channel,
                                     "NEURO_BRIDGE244_GENERATION": str(GENERATION)}):
            first = manager_type(SimpleNamespace(), engine_idxs=[0],
                custom_stat_loggers=factories, enable_default_loggers=False)
            managers.append(first)
            first.log_engine_initialized()
            first_plugin = _plugin(first, scope)
            assert first_plugin.observer.status == "declared"
            record(first, stats())
            _refresh(now, wall_now)
            initial = reader.read()
            assert initial.valid, initial.error
            assert initial.snapshot.kind == "snapshot"
            assert initial.snapshot.generation == GENERATION
            assert initial.snapshot.engine_index == 0
            assert first_plugin.observer.status == "active"

            second = manager_type(SimpleNamespace(), engine_idxs=[0],
                custom_stat_loggers=factories, enable_default_loggers=False)
            managers.append(second)
            second.log_engine_initialized()
            second_plugin = _plugin(second, scope)
            record(second, stats(1))
            duplicate = dict(status=second_plugin.observer.status,
                             published=second_plugin.observer.published)
            assert duplicate == dict(status="unavailable", published=0), duplicate
            second_plugin.close()

            record(first, stats(1))
            _refresh(now, wall_now)
            continued = reader.read()
            assert continued.valid, continued.error
            assert continued.snapshot.sequence == 2
            assert continued.snapshot.stats["iteration_index"] == 1

            first_plugin.observer._adapter.crash()
            _refresh(now, wall_now)
            cached = reader.read()
            assert cached.valid, cached.error
            now[0] += TTL_NS
            wall_now[0] += TTL_NS
            expired = reader.read()
            assert expired.error == "stale", expired.error
            record(first, stats(2))
            loss_status = first_plugin.observer.status
            assert loss_status == "lost", loss_status

        return {
            "schema": "lifecycle279.v1",
            "r43_base_commit": R43_BASE_COMMIT,
            "loggers_sha256": R43_LOGGERS_SHA256,
            "async_llm_sha256": R43_ASYNC_LLM_SHA256,
            "execution": "pinned manager AST, actual discovery wrapper, plugin and transport",
            "discovery": "load_stat_logger_plugin_factories with stub registry",
            "engine_indexes": [0],
            "manager_close_available": hasattr(first, "close"),
            "async_shutdown_references_logger_manager":
                _async_shutdown_references_logger(async_raw),
            "cold_start": cold,
            "full_snapshot": {
                "generation": continued.snapshot.generation,
                "engine_index": continued.snapshot.engine_index,
                "kind": continued.snapshot.kind,
                "sequence": continued.snapshot.sequence,
            },
            "duplicate": duplicate,
            "duplicate_close_preserved_first": continued.valid,
            "source_loss": {
                "cached_valid_before_ttl": cached.valid,
                "after_ttl": expired.error,
                "observer_status": loss_status,
            },
            "frontend_callback_returns": heartbeat[0],
            "stubs": ["VllmConfig", "default/Prometheus loggers", "plugin registry",
                      "synthetic stats"],
            "unverified": ["model inference", "live TP4 scheduler", "async cadence"],
        }
    finally:
        reader.close()
        for manager in managers:
            _plugin(manager, scope).close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--loggers", required=True)
    parser.add_argument("--async-llm", required=True)
    args = parser.parse_args()
    print(json.dumps(run_probe(args.loggers, args.async_llm), sort_keys=True))


if __name__ == "__main__":
    main()
