# SPDX-License-Identifier: MIT
import ast
import asyncio
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import time
import types
import unittest
from contextlib import nullcontext
from types import SimpleNamespace


_REPOSITORY = Path(__file__).resolve().parents[4]
_PATCH = Path(__file__).with_name("origintime388.patch")
_SOURCE = os.environ.get("NEURO_ORIGINTIME388_SOURCE")
_MSGSPEC = importlib.util.find_spec("msgspec") is not None
if _MSGSPEC:
    import msgspec


_SOURCES = {
    "vllm/v1/engine/__init__.py": "733a21948cc1b6ff4e00907120febd0e4eac993eab19474b3ac8a801497c4115",
    "vllm/v1/metrics/stats.py": "5c925d3c9ba8b81c52eac9cff74a2fe468d14cf710b581ab7eb5ca848450e4a6",
    "vllm/v1/engine/async_llm.py": "1ae2a81f39dc56f7136ec9aa19aedc4dd2d3f39601228f00a43d2d18687009a9",
    "vllm/v1/engine/llm_engine.py": "b3a9df98e2f0f1cd29fcbb7b079c292f680902a9b578d0d1002015a9a7d6cf15",
    "vllm/v1/core/sched/scheduler.py": "ac2bd3f58cfb8f7b2e8ccb1c60b4d186a0445c10d11d8236962fb87c3ca1e323",
    "vllm/v1/metrics/loggers.py": "a17291f044251f1586457b6bd1542f98660724dd07a426d61ce852186b95b9e1",
}


def _definition(raw, class_name, namespace, method=None):
    source = raw.decode()
    tree = ast.parse(source)
    node = next(node for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == class_name)
    if method is not None:
        node = next(node for node in node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == method)
    segment = ast.get_source_segment(source, node)
    exec(compile(segment, f"pinned:{class_name}.{method or ''}", "exec"), namespace)
    return namespace[method or class_name]


def _output_type(raw):
    class Dummy:
        pass
    return _definition(raw, "EngineCoreOutputs", {
        "msgspec": msgspec,
        "time": time,
        "EngineCoreOutput": Dummy,
        "SchedulerStats": Dummy,
        "UtilityOutput": Dummy,
    })


def _iteration_type(raw):
    class Dummy:
        def __init__(self, *args, **kwargs):
            pass
    return _definition(raw, "IterationStats", {
        "time": time,
        "envs": SimpleNamespace(VLLM_COMPUTE_NANS_IN_LOGITS=False),
        "PromptTokenStats": Dummy,
        "FinishedRequestStats": Dummy,
        "RequestStateStats": Dummy,
    })


def _manager_type(raw):
    return _definition(raw, "StatLoggerManager", {
        "SchedulerStats": object,
        "IterationStats": object,
        "MultiModalCacheStats": object,
    }, method="record")


class _Sink:
    def __init__(self):
        self.calls = []

    def record(self, scheduler_stats, iteration_stats, mm_cache_stats=None, engine_idx=0):
        self.calls.append((scheduler_stats, iteration_stats, mm_cache_stats, engine_idx))


class _Processor:
    def __init__(self):
        self.iterations = []
        self.errors = []

    def process_outputs(self, outputs, timestamp=None, iteration_stats=None,
                        weight_version=None, engine_core_timestamp=None):
        self.iterations.append(iteration_stats)
        return SimpleNamespace(request_outputs=[], reqs_to_abort=[])

    def update_scheduler_stats(self, _stats):
        return None

    def propagate_error(self, error):
        self.errors.append(error)


class _Stop(Exception):
    pass


class PatchTextTest(unittest.TestCase):
    def test_only_the_five_intended_upstream_files_are_patched(self):
        patch = _PATCH.read_text()
        paths = {line.removeprefix("diff --git a/").split(" ", 1)[0]
                 for line in patch.splitlines() if line.startswith("diff --git a/")}
        self.assertEqual(paths, set(_SOURCES) - {"vllm/v1/metrics/loggers.py"})
        self.assertNotIn("KIT1", patch)

    def test_one_new_clock_call_is_guarded_by_log_stats(self):
        patch = _PATCH.read_text()
        self.assertEqual(patch.count("+            time.clock_gettime_ns(time.CLOCK_BOOTTIME)"), 1)
        self.assertIn("+            if self.log_stats else None", patch)


@unittest.skipUnless(_SOURCE, "set NEURO_ORIGINTIME388_SOURCE to the pinned upstream tree")
@unittest.skipUnless(_MSGSPEC, "serialization replay requires msgspec in an isolated environment")
class PinnedSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._temp.name)
        cls.original = {}
        source_root = Path(_SOURCE)
        for relative, expected in _SOURCES.items():
            raw = (source_root / relative).read_bytes()
            if hashlib.sha256(raw).hexdigest() != expected:
                raise RuntimeError(f"unexpected upstream source: {relative}")
            cls.original[relative] = raw
            target = cls.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        subprocess.run(["git", "apply", "--check", str(_PATCH)], cwd=cls.root, check=True)
        subprocess.run(["git", "apply", str(_PATCH)], cwd=cls.root, check=True)
        subprocess.run(["git", "apply", "-R", "--check", str(_PATCH)], cwd=cls.root, check=True)
        cls.patched = {relative: (cls.root / relative).read_bytes() for relative in _SOURCES}
        for relative, raw in cls.patched.items():
            compile(raw, relative, "exec")
        cls.original_output_type = _output_type(cls.original["vllm/v1/engine/__init__.py"])
        cls.output_type = _output_type(cls.patched["vllm/v1/engine/__init__.py"])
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

    def outputs(self, stamp=123456):
        return self.output_type(
            outputs=[SimpleNamespace()],
            scheduler_stats=SimpleNamespace(),
            timestamp=123.0,
            iteration_boottime_ns=stamp,
        )

    def test_patch_changes_only_the_selected_sources_and_reverse_is_clean(self):
        changed = {relative for relative in _SOURCES
                   if self.original[relative] != self.patched[relative]}
        self.assertEqual(changed, set(_SOURCES) - {"vllm/v1/metrics/loggers.py"})

    def test_msgspec_compatibility_and_origin_round_trip(self):
        original = self.original_output_type()
        patched = self.output_type()
        original_wire = msgspec.msgpack.encode(original)
        patched_wire = msgspec.msgpack.encode(patched)
        self.assertEqual(len(patched_wire) - len(original_wire), 1)
        decoded = msgspec.msgpack.decode(original_wire, type=self.output_type)
        self.assertIsNone(decoded.iteration_boottime_ns)
        legacy = msgspec.msgpack.decode(patched_wire, type=self.original_output_type)
        self.assertEqual(legacy.outputs, patched.outputs)
        stamped = self.output_type(outputs=[], iteration_boottime_ns=123456)
        decoded = msgspec.msgpack.decode(msgspec.msgpack.encode(stamped),
                                         type=self.output_type)
        self.assertEqual(decoded.iteration_boottime_ns, 123456)
        legacy = msgspec.msgpack.decode(msgspec.msgpack.encode(stamped),
                                        type=self.original_output_type)
        self.assertEqual(legacy.outputs, stamped.outputs)

    def test_iteration_stats_keeps_the_default_constructor(self):
        self.assertIsNone(self.iteration_type().iteration_boottime_ns)
        self.assertEqual(self.iteration_type(123456).iteration_boottime_ns, 123456)

    def test_sync_step_forwards_origin_to_stat_logger(self):
        raw = self.patched["vllm/v1/engine/llm_engine.py"]
        step = _definition(raw, "LLMEngine", {
            "IterationStats": self.iteration_type,
            "RequestOutput": object,
            "PoolingRequestOutput": object,
            "record_function_or_nullcontext": lambda _name: nullcontext(),
        }, method="step")
        outputs = self.outputs()
        manager, sink = self.manager()
        processor = _Processor()
        owner = SimpleNamespace(
            should_execute_dummy_batch=False,
            engine_core=SimpleNamespace(
                get_output=lambda: outputs,
                abort_requests=lambda requests: None,
            ),
            log_stats=True,
            output_processor=processor,
            renderer=SimpleNamespace(mm_processor_cache=None, stat_mm_cache=lambda: None),
            logger_manager=manager,
            do_log_stats_with_interval=lambda: None,
        )
        step(owner)
        self.assertEqual(processor.iterations[0].iteration_boottime_ns, 123456)
        self.assertIs(sink.calls[0][1], processor.iterations[0])
        self.assertEqual(sink.calls[0][1].iteration_boottime_ns, 123456)

    def run_async(self, outputs, chunk_size):
        raw = self.patched["vllm/v1/engine/async_llm.py"]
        logger = SimpleNamespace(exception=lambda *args: None)
        run_handler = _definition(raw, "AsyncLLM", {
            "IterationStats": self.iteration_type,
            "envs": SimpleNamespace(VLLM_V1_OUTPUT_PROC_CHUNK_SIZE=chunk_size),
            "asyncio": asyncio,
            "logger": logger,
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

            async def abort_requests_async(self, _requests):
                return None

        async def scenario():
            owner = SimpleNamespace(
                output_handler=None,
                engine_core=Engine(),
                output_processor=processor,
                log_stats=True,
                logger_manager=manager,
                renderer=SimpleNamespace(mm_processor_cache=None,
                                         stat_mm_cache=lambda: None),
            )
            run_handler(owner)
            await owner.output_handler

        asyncio.run(scenario())
        return processor, sink

    def test_async_handler_forwards_origin_to_stat_logger(self):
        processor, sink = self.run_async(self.outputs(), 64)
        self.assertEqual(processor.iterations[0].iteration_boottime_ns, 123456)
        self.assertEqual(len(sink.calls), 1, repr(processor.errors))
        self.assertIs(sink.calls[0][1], processor.iterations[0])
        self.assertEqual(len(processor.errors), 1)

    def test_async_chunks_reuse_one_iteration_and_origin(self):
        outputs = self.outputs()
        outputs.outputs.append(SimpleNamespace())
        processor, sink = self.run_async(outputs, 1)
        self.assertEqual(len(processor.iterations), 2)
        self.assertIs(processor.iterations[0], processor.iterations[1])
        self.assertEqual(processor.iterations[0].iteration_boottime_ns, 123456)
        self.assertEqual(len(sink.calls), 1)

    def test_disabled_mode_does_not_construct_iteration_stats(self):
        raw = self.patched["vllm/v1/engine/llm_engine.py"]
        step = _definition(raw, "LLMEngine", {
            "IterationStats": self.iteration_type,
            "RequestOutput": object,
            "PoolingRequestOutput": object,
            "record_function_or_nullcontext": lambda _name: nullcontext(),
        }, method="step")
        outputs = self.outputs(stamp=None)
        manager, sink = self.manager()
        processor = _Processor()
        owner = SimpleNamespace(
            should_execute_dummy_batch=False,
            engine_core=SimpleNamespace(
                get_output=lambda: outputs,
                abort_requests=lambda requests: None,
            ),
            log_stats=False,
            output_processor=processor,
            renderer=SimpleNamespace(mm_processor_cache=None, stat_mm_cache=lambda: None),
            logger_manager=manager,
            do_log_stats_with_interval=lambda: None,
        )
        step(owner)
        self.assertEqual(processor.iterations, [None])
        self.assertIs(sink.calls[0][1], None)


if __name__ == "__main__":
    unittest.main()
