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


def measure(logger, iterations, acknowledge=None):
    """Time one frontend call only. Optional pacing is outside that interval."""
    data = controls = 0
    send_error = None
    adapter = getattr(logger, "_adapter", None)
    if adapter is not None:
        had_override = "_publish" in vars(adapter)
        publish = adapter._publish

        def counted_publish(kind, values):
            nonlocal data, controls, send_error
            try:
                publish(kind, values)
            except OSError as error:
                if send_error is None:
                    send_error = dict(type=type(error).__name__, errno=error.errno)
                raise
            if kind in ("stop", "unsupported"):
                controls += 1
            else:
                data += 1

        adapter._publish = counted_publish

    timings, after_failure = [], []
    failure_index = failure_ns = None
    try:
        for index in range(iterations):
            scheduler = stats(index)
            before = data
            started = time.perf_counter_ns()
            logger.record(scheduler, scheduler, engine_idx=0)
            elapsed = time.perf_counter_ns() - started
            if adapter is None or data > before:
                if failure_index is not None:
                    raise RuntimeError("unexpected recovery after terminal failure")
                timings.append(elapsed)
                if acknowledge is not None:
                    acknowledge()
            elif not adapter._closed:
                raise RuntimeError("missing publication on open adapter")
            elif failure_index is None:
                failure_index, failure_ns = index, elapsed
            else:
                after_failure.append(elapsed)
    finally:
        if adapter is not None:
            if had_override:
                adapter._publish = publish
            else:
                del adapter._publish
    return {
        "callback": summary(timings),
        "socket_accepted": data,
        "control_accepted": controls,
        "first_failure_index": failure_index,
        "first_failure_ns": failure_ns,
        "after_failure": summary(after_failure),
        "send_error": send_error,
    }


class CountingReader(SnapshotReader):
    received = 0

    def _receive(self):
        item = super()._receive()
        if isinstance(item, bytes):
            self.received += 1
        return item


def receive(pipe, timeout=5):
    if not pipe.poll(timeout):
        raise TimeoutError("reader did not respond")
    return pipe.recv()


def reader_worker(channel, mode, pipe, finished):
    processed = 0
    with pipe, CountingReader(channel, 1) as reader:
        pipe.send("ready")
        if mode in ("active", "paced"):
            while True:
                # The last send happens before finished. Check the socket
                # after the flag so we cannot overlook a final datagram.
                done = finished.is_set()
                if not reader.wait_readable(0 if done else .01):
                    if done:
                        outcome = "drained"
                        break
                    if not multiprocessing.parent_process().is_alive():
                        return
                    continue
                batch = reader.read()
                if not batch.valid:
                    outcome = batch.error
                    break
                processed += len(batch.observations)
                if mode == "paced":
                    pipe.send("ack")
        else:
            if not finished.wait(30):
                raise TimeoutError("producer did not finish")
            outcome = "unread" if mode == "slow" else "lost"
        # Close before reporting, especially for the lost-reader case.
        reader.close()
        pipe.send(dict(reader_received=reader.received,
                       reader_processed=processed, reader_outcome=outcome))


def create_plugin(channel):
    settings = {"NEURO_BRIDGE244_CHANNEL": channel, "NEURO_BRIDGE244_GENERATION": "1"}
    previous = {key: os.environ.get(key) for key in settings}
    try:
        os.environ.update(settings)
        return plugin_class()(SimpleNamespace())
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


MODES = ("paced", "active", "slow", "lost", "startup_missing")


def run_scenario(mode, iterations=5000):
    if mode not in MODES:
        raise ValueError("unknown scenario")
    if type(iterations) is not int or not 100 <= iterations <= 100_000:
        raise ValueError("iterations must be 100..100000")
    result = dict(schema="callback260.v2", scenario=mode, iterations=iterations,
                  baseline=measure(EmptyLogger(), iterations))
    channel = f"callback260-{os.getpid()}-{secrets.token_hex(6)}"
    if mode == "startup_missing":
        try:
            plugin = create_plugin(channel)
        except (ConnectionRefusedError, FileNotFoundError) as error:
            return dict(result, startup_error=type(error).__name__)
        plugin.close()
        raise AssertionError("readerless plugin unexpectedly initialized")

    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(False)
    finished = context.Event()
    process = context.Process(target=reader_worker, args=(channel, mode, child, finished),
                              daemon=True)

    def acknowledge():
        reply = receive(parent)
        if reply != "ack":
            raise RuntimeError(f"reader did not validate publication: {reply}")

    plugin = None
    process.start()
    child.close()
    try:
        if receive(parent) != "ready":
            raise RuntimeError("reader did not start")
        plugin = create_plugin(channel)
        if mode == "lost":
            finished.set()
            result.update(receive(parent))
        result["measured"] = measure(plugin, iterations,
                                     acknowledge if mode == "paced" else None)
        if mode != "lost":
            finished.set()
            result.update(receive(parent))
        return result
    finally:
        finished.set()
        if plugin is not None:
            # No stop datagram in the measured data batch. The reader has
            # closed by now, so release just the local descriptor.
            plugin._adapter.crash()
        process.join(2)
        if process.is_alive():
            process.terminate()
            process.join(2)
        parent.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=MODES)
    parser.add_argument("--iterations", type=int, default=5000)
    args = parser.parse_args()
    print(json.dumps(run_scenario(args.scenario, args.iterations)))


if __name__ == "__main__":
    main()
