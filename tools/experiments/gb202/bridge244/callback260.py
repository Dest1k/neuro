# SPDX-License-Identifier: MIT
"""Measure the actual frontend callback and distinct failure paths on local CPU."""
import argparse
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge244 import SnapshotReader


def stats(index=0):
    details = SimpleNamespace(iteration_index=index, num_ctx_requests=0,
        num_ctx_tokens=0, num_generation_requests=1, num_generation_tokens=6,
        elapsed_ms=1.0, is_dummy=False)
    return SimpleNamespace(num_running_reqs=1, num_waiting_reqs=0,
        num_skipped_waiting_reqs=0, kv_cache_usage=.25, iteration_details=details,
        iteration_timestamp=time.time())


def summary(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "count": len(values),
        "p50_ns": ordered[(len(ordered) * 50 - 1) // 100],
        "p95_ns": ordered[(len(ordered) * 95 - 1) // 100],
        "p99_ns": ordered[(len(ordered) * 99 - 1) // 100],
        "max_ns": ordered[-1],
        "mean_ns": sum(values) // len(values),
    }


def plugin_class():
    path = Path(__file__).with_name("bridge244_plugin.py")
    spec = importlib.util.spec_from_file_location("callback260_plugin", path)
    module = importlib.util.module_from_spec(spec)
    name = "vllm.v1.metrics.loggers"
    previous = sys.modules.get(name)
    sys.modules[name] = SimpleNamespace(
        StatLoggerBase=type("StatLoggerBase", (), {}))
    try:
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            del sys.modules[name]
        else:
            sys.modules[name] = previous
    return module.BridgeStatLogger


class EmptyLogger:
    def record(self, scheduler_stats, iteration_stats, engine_idx=0):
        pass


def measure(logger, iterations, after_record=None):
    accepted = [0]
    send_errors = []
    adapter = getattr(logger, "_adapter", None)
    if adapter is not None:
        original_publish = adapter._publish

        def counted_publish(kind, values):
            try:
                original_publish(kind, values)
            except OSError as error:
                if not send_errors:
                    send_errors.append(dict(type=type(error).__name__, errno=error.errno))
                raise
            accepted[0] += 1

        adapter._publish = counted_publish

    timings, exceptions, after_failure = [], [], []
    failure_index = failure_ns = None
    for index in range(iterations):
        scheduler = stats(index)
        started = time.perf_counter_ns()
        try:
            logger.record(scheduler, scheduler, engine_idx=0)
        except Exception as error:
            exceptions.append(type(error).__name__)
        elapsed = time.perf_counter_ns() - started
        timings.append(elapsed)
        if adapter is not None and adapter._closed and failure_index is None:
            failure_index, failure_ns = index, elapsed
        elif failure_index is not None:
            after_failure.append(elapsed)
        if after_record is not None:
            after_record(index + 1)
    return {
        "callback": summary(timings),
        "socket_accepted": accepted[0],
        "first_failure_index": failure_index,
        "first_failure_ns": failure_ns,
        "after_failure": summary(after_failure),
        "send_error": send_errors[0] if send_errors else None,
        "exceptions": sorted(set(exceptions)),
    }


def reader_worker(channel, generation, mode, ready, release):
    reader = SnapshotReader(channel, generation)
    ready.send("ready")
    processed = 0
    if mode in ("active", "paced"):
        while not release.is_set():
            result = reader.read()
            if result.valid:
                processed += len(result.observations)
                if mode == "paced" and result.observations:
                    ready.send(("progress", processed))
            elif result.error == "stop":
                break
            elif result.error == "no_data":
                reader.wait_readable(.01)
            else:
                break
    else:
        release.wait(2)
    reader.close()
    ready.send({"processed": processed})


def run_scenario(mode, iterations=5000):
    if mode not in ("active", "paced", "slow", "lost", "startup_missing"):
        raise ValueError("unknown scenario")
    if type(iterations) is not int or not 100 <= iterations <= 100_000:
        raise ValueError("iterations must be 100..100000")
    baseline = measure(EmptyLogger(), iterations)
    if mode == "startup_missing":
        channel = f"missing-{secrets.token_hex(8)}"
        previous = dict(os.environ)
        os.environ["NEURO_BRIDGE244_CHANNEL"] = channel
        os.environ["NEURO_BRIDGE244_GENERATION"] = "1"
        try:
            plugin_class()(SimpleNamespace())
        except (ConnectionRefusedError, FileNotFoundError) as error:
            return dict(schema="callback260.v1", scenario=mode, iterations=iterations,
                        baseline=baseline, startup_error=type(error).__name__)
        finally:
            os.environ.clear()
            os.environ.update(previous)
        raise AssertionError("readerless plugin unexpectedly initialized")

    context = multiprocessing.get_context("spawn")
    channel = f"callback260-{os.getpid()}-{secrets.token_hex(6)}"
    parent, child = context.Pipe(False)
    release = context.Event()
    process = context.Process(target=reader_worker,
                              args=(channel, 1, mode, child, release))
    process.start()
    previous = dict(os.environ)
    plugin = None
    reader_result = None
    try:
        if parent.recv() != "ready":
            raise RuntimeError("reader did not start")
        os.environ["NEURO_BRIDGE244_CHANNEL"] = channel
        os.environ["NEURO_BRIDGE244_GENERATION"] = "1"
        plugin = plugin_class()(SimpleNamespace())
        if mode == "lost":
            release.set()
            reader_result = parent.recv()

        def progress(expected):
            if not parent.poll(5):
                raise RuntimeError("reader progress timeout")
            message = parent.recv()
            if (not isinstance(message, tuple) or len(message) != 2
                    or message[0] != "progress" or message[1] < expected):
                raise RuntimeError(f"reader stopped before record {expected}")

        result = dict(schema="callback260.v1", scenario=mode, iterations=iterations,
                      baseline=baseline, measured=measure(plugin, iterations,
                          after_record=progress if mode == "paced" else None))
        if mode in ("active", "paced"):
            plugin.close()
        elif mode == "slow":
            release.set()
        if mode != "lost":
            reader_result = parent.recv()
        result["reader_processed"] = reader_result["processed"]
        result["exceptions"] = sorted(set(result["measured"]["exceptions"]))
        return result
    finally:
        os.environ.clear()
        os.environ.update(previous)
        release.set()
        if plugin is not None:
            plugin.close()
        process.join(2)
        if process.is_alive():
            process.terminate()
            process.join(2)
        parent.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("active", "paced", "slow", "lost", "startup_missing"))
    parser.add_argument("--iterations", type=int, default=5000)
    args = parser.parse_args()
    print(json.dumps(run_scenario(args.scenario, args.iterations)))


if __name__ == "__main__":
    main()
