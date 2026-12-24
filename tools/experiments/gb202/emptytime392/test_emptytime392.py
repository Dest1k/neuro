# SPDX-License-Identifier: MIT
import asyncio
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from dataclasses import dataclass
from types import SimpleNamespace


_REPOSITORY = Path(__file__).resolve().parents[4]
_INCREMENTAL = Path(__file__).with_name("emptytime392.patch")
_BASE = _REPOSITORY / "tools/experiments/gb202/origintime388/origintime388.patch"
_SOURCE = os.environ.get("NEURO_EMPTYTIME392_SOURCE")
_MSGSPEC = importlib.util.find_spec("msgspec") is not None
sys.path.insert(0, str(_REPOSITORY / "tools/experiments/gb202/origintime388"))
from test_origintime388 import (  # noqa: E402
    _Stop,
    _definition,
    _iteration_type,
    _manager_type,
    _output_type,
    _Processor,
    _Sink,
)
if _MSGSPEC:
    import msgspec


_SOURCES = {
    "vllm/v1/engine/__init__.py": "733a21948cc1b6ff4e00907120febd0e4eac993eab19474b3ac8a801497c4115",
    "vllm/v1/metrics/stats.py": "5c925d3c9ba8b81c52eac9cff74a2fe468d14cf710b581ab7eb5ca848450e4a6",
    "vllm/v1/engine/async_llm.py": "1ae2a81f39dc56f7136ec9aa19aedc4dd2d3f39601228f00a43d2d18687009a9",
    "vllm/v1/engine/llm_engine.py": "b3a9df98e2f0f1cd29fcbb7b079c292f680902a9b578d0d1002015a9a7d6cf15",
    "vllm/v1/core/sched/scheduler.py": "ac2bd3f58cfb8f7b2e8ccb1c60b4d186a0445c10d11d8236962fb87c3ca1e323",
    "vllm/v1/metrics/loggers.py": "a17291f044251f1586457b6bd1542f98660724dd07a426d61ce852186b95b9e1",
    "vllm/v1/engine/core.py": "9d38f615eb8ede57a1250f5962ff9a5693f74adece8cea5e4ec6f46b616b075e",
}


def _details_type(raw):
    return dataclass(_definition(raw, "SchedulerIterationDetails", {}))


def _details(details_type, **changes):
    values = dict(
        iteration_index=0,
        num_ctx_requests=1,
        num_ctx_tokens=10,
        num_generation_requests=0,
        num_generation_tokens=0,
        elapsed_ms=1.0,
    )
    values.update(changes)
    return details_type(**values)


class PatchTextTest(unittest.TestCase):
    def test_incremental_patch_is_limited_to_details_and_existing_attachment(self):
        patch = _INCREMENTAL.read_text()
        paths = {line.removeprefix("diff --git a/").split(" ", 1)[0]
                 for line in patch.splitlines() if line.startswith("diff --git a/")}
        self.assertEqual(paths, {"vllm/v1/metrics/stats.py", "vllm/v1/engine/core.py"})

    def test_no_additional_clock_or_iteration_stats_is_added(self):
        patch = _INCREMENTAL.read_text()
        self.assertNotIn("clock_gettime", patch)
        self.assertNotIn("IterationStats(", patch)


@unittest.skipUnless(_SOURCE, "set NEURO_EMPTYTIME392_SOURCE to the pinned upstream tree")
@unittest.skipUnless(_MSGSPEC, "serialization replay requires msgspec in an isolated environment")
class PinnedEmptyBatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._temp.name)
        source_root = Path(_SOURCE)
        cls.original = {}
        for relative, expected in _SOURCES.items():
            raw = (source_root / relative).read_bytes()
            if hashlib.sha256(raw).hexdigest() != expected:
                raise RuntimeError(f"unexpected upstream source: {relative}")
            cls.original[relative] = raw
            target = cls.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        subprocess.run(["git", "apply", "--check", str(_BASE)], cwd=cls.root, check=True)
        subprocess.run(["git", "apply", str(_BASE)], cwd=cls.root, check=True)
        subprocess.run(["git", "apply", "--check", str(_INCREMENTAL)], cwd=cls.root, check=True)
        subprocess.run(["git", "apply", str(_INCREMENTAL)], cwd=cls.root, check=True)
        subprocess.run(["git", "apply", "-R", "--check", str(_INCREMENTAL)], cwd=cls.root, check=True)
        cls.patched = {relative: (cls.root / relative).read_bytes() for relative in _SOURCES}
        for relative, raw in cls.patched.items():
            compile(raw, relative, "exec")
        cls.output_type = _output_type(cls.patched["vllm/v1/engine/__init__.py"])
        cls.original_details_type = _details_type(cls.original["vllm/v1/metrics/stats.py"])
        cls.details_type = _details_type(cls.patched["vllm/v1/metrics/stats.py"])
        cls.attach = staticmethod(_definition(
            cls.patched["vllm/v1/engine/core.py"], "EngineCore", {
                "EngineCoreOutputs": cls.output_type,
                "SchedulerIterationDetails": cls.details_type,
            }, method="_attach_iteration_details"))
        cls.iteration_type = _iteration_type(cls.patched["vllm/v1/metrics/stats.py"])
        cls.manager_record = _manager_type(cls.patched["vllm/v1/metrics/loggers.py"])

    @classmethod
    def tearDownClass(cls):
        cls._temp.cleanup()

    def manager(self):
        sink = _Sink()
        manager = SimpleNamespace(stat_loggers=[sink])
        manager.record = types.MethodType(type(self).manager_record, manager)
        return manager, sink

    def test_empty_batch_reaches_logger_with_details_origin_and_no_iteration_stats(self):
        outputs = self.output_type(
            outputs=[], scheduler_stats=SimpleNamespace(iteration_details=None),
            timestamp=123.0, iteration_boottime_ns=123456,
        )
        details = _details(self.details_type)
        self.attach(SimpleNamespace(), {0: outputs}, details)
        raw = self.patched["vllm/v1/engine/async_llm.py"]

        def no_iteration_stats(*_args):
            raise AssertionError("must not fabricate IterationStats")

        run_handler = _definition(raw, "AsyncLLM", {
            "IterationStats": no_iteration_stats,
            "envs": SimpleNamespace(VLLM_V1_OUTPUT_PROC_CHUNK_SIZE=64),
            "asyncio": asyncio,
            "logger": SimpleNamespace(exception=lambda *args: None),
            "get_elastic_ep_rank_retired": lambda: False,
            "EngineDeadError": _Stop,
        }, method="_run_output_handler")
        manager, sink = self.manager()
        processor = _Processor()

        class Engine:
            def __init__(self):
                self.delivered = False

            async def get_output_async(self):
                if self.delivered:
                    raise _Stop()
                self.delivered = True
                return outputs

        async def scenario():
            owner = SimpleNamespace(
                output_handler=None, engine_core=Engine(), output_processor=processor,
                log_stats=True, logger_manager=manager,
                renderer=SimpleNamespace(mm_processor_cache=None,
                                         stat_mm_cache=lambda: None),
            )
            run_handler(owner)
            await owner.output_handler

        asyncio.run(scenario())
        self.assertEqual(processor.iterations, [])
        self.assertEqual(len(sink.calls), 1)
        scheduler_stats, iteration_stats, _, _ = sink.calls[0]
        self.assertIs(iteration_stats, None)
        self.assertEqual(scheduler_stats.iteration_details.iteration_boottime_ns, 123456)

    def test_two_clients_do_not_broadcast_scheduler_details(self):
        first = self.output_type(
            outputs=[SimpleNamespace()],
            scheduler_stats=SimpleNamespace(iteration_details=None),
            iteration_boottime_ns=123456,
        )
        second = self.output_type(outputs=[SimpleNamespace()],
                                  iteration_boottime_ns=123456)
        details = _details(self.details_type)
        self.attach(SimpleNamespace(), {7: first, 9: second}, details)
        self.assertIs(first.scheduler_stats.iteration_details, details)
        self.assertEqual(details.iteration_boottime_ns, 123456)
        self.assertIsNone(second.scheduler_stats)

    def test_empty_output_map_uses_client_zero(self):
        details = _details(self.details_type)
        owner = SimpleNamespace(
            _make_iteration_details_stats=lambda value: SimpleNamespace(
                iteration_details=value)
        )
        outputs = {}
        self.attach(owner, outputs, details)
        self.assertEqual(set(outputs), {0})
        self.assertEqual(outputs[0].scheduler_stats.iteration_details.iteration_boottime_ns,
                         details.iteration_boottime_ns)

    def test_service_or_disabled_details_remain_absent(self):
        outputs = {0: self.output_type(outputs=[], iteration_boottime_ns=123456)}
        self.attach(SimpleNamespace(), outputs, None)
        self.assertIsNone(outputs[0].scheduler_stats)
        details = _details(self.details_type)
        self.assertIsNone(details.iteration_boottime_ns)

    def test_details_msgspec_round_trip_and_legacy_decoder(self):
        original = _details(self.original_details_type)
        patched = _details(self.details_type)
        original_wire = msgspec.msgpack.encode(original)
        patched_wire = msgspec.msgpack.encode(patched)
        decoded = msgspec.msgpack.decode(original_wire, type=self.details_type)
        self.assertIsNone(decoded.iteration_boottime_ns)
        legacy = msgspec.msgpack.decode(patched_wire, type=self.original_details_type)
        self.assertEqual(legacy.iteration_index, 0)
        stamped = _details(self.details_type, iteration_boottime_ns=123456)
        decoded = msgspec.msgpack.decode(msgspec.msgpack.encode(stamped),
                                         type=self.details_type)
        self.assertEqual(decoded.iteration_boottime_ns, 123456)
        legacy = msgspec.msgpack.decode(msgspec.msgpack.encode(stamped),
                                        type=self.original_details_type)
        self.assertEqual(legacy.iteration_index, 0)


if __name__ == "__main__":
    unittest.main()
