# SPDX-License-Identifier: MIT
"""CPU replay of the scheduler output path with the b3a622d fixture.

Set NEURO_EMPTYTIME392_SOURCE to the pinned vLLM source tree. Run with
python -IB replay392.py /path/to/gb202/emptytime392 and msgspec 0.23.0.
The clock, statistics factory, request outputs and transport are fixtures.
"""
import argparse
import hashlib
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock


def scheduler_tail(test, clock):
    source = test.patched["vllm/v1/core/sched/scheduler.py"].decode()
    start = source.index("        iteration_boottime_ns = (", source.index("    def update_from_output("))
    end = source.index("\n", source.index("        return engine_core_outputs", start))
    namespace = dict(time=clock, EngineCoreOutputs=test.output_type)
    signature = (
        "def assemble(self, outputs, spec_decoding_stats=None, kv_connector_stats=None, "
        "cudagraph_stats=None, perf_stats=None, ec_connector_stats=None):\n"
    )
    exec(compile(signature + source[start:end], "scheduler.update_from_output", "exec"), namespace)
    return namespace["assemble"]


def replay(test, details, run_async):
    clock = SimpleNamespace(CLOCK_BOOTTIME=time.CLOCK_BOOTTIME,
                            clock_gettime_ns=Mock(return_value=123456))
    assemble = scheduler_tail(test, clock)
    core = SimpleNamespace(_make_iteration_details_stats=lambda d: SimpleNamespace(iteration_details=d))

    def batch(outputs, *, finished=None, enabled=True):
        clock.clock_gettime_ns.reset_mock()
        stats = SimpleNamespace(iteration_details=None) if enabled else None
        scheduler = SimpleNamespace(log_stats=enabled, finished_req_ids_dict=finished,
                                    make_stats=lambda *args, **kwargs: stats)
        packets = assemble(scheduler, outputs)
        if enabled:
            clock.clock_gettime_ns.assert_called_once_with(time.CLOCK_BOOTTIME)
            assert all(p.iteration_boottime_ns == 123456 for p in packets.values())
            assert next(iter(packets.values())).scheduler_stats is stats
        else:
            clock.clock_gettime_ns.assert_not_called()
            assert all(p.iteration_boottime_ns is None and p.scheduler_stats is None
                       for p in packets.values())
        return packets

    # Start with zero client entries. The scheduler itself must create client zero.
    packets = batch({})
    assert list(packets) == [0] and not packets[0].outputs
    test.attach(core, packets, details(test.details_type))
    processor, sink = run_async(test, packets[0], 64)
    assert not processor.iterations and len(sink.calls) == 1
    stats, iteration, *_ = sink.calls[0]
    assert iteration is None and stats.iteration_details.iteration_boottime_ns == 123456

    for first, second in [(7, 9), (9, 7)]:
        packets = batch({first: [object()], second: [object()]})
        test.attach(core, packets, details(test.details_type))
        assert packets[first].scheduler_stats.iteration_details.iteration_boottime_ns == 123456
        assert packets[second].scheduler_stats is None

    packets = batch({}, finished={9: {"done"}})
    test.attach(core, packets, details(test.details_type))
    assert list(packets) == [9] and packets[9].finished_requests == {"done"}
    assert packets[9].scheduler_stats.iteration_details.iteration_boottime_ns == 123456

    batch({7: [object()]}, enabled=False)
    assert batch({}, enabled=False) == {}
    # Core-only fallback has no scheduler observation from which to copy a stamp.
    fallback = {}
    test.attach(core, fallback, details(test.details_type))
    assert fallback[0].scheduler_stats.iteration_details.iteration_boottime_ns is None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    folder = parser.parse_args().fixture.resolve(strict=True)
    if not __debug__:
        parser.error("assertions must be enabled")
    for path, digest in [
        ("test_emptytime392.py", "e188566705022d6979005b0266d4e1dab0e06dd1a80b8bffad3923d960661bca"),
        ("emptytime392.patch", "2a7f41d6b08ffd50260166f11db3f4241c55fde1dee23cbf5e4650fbd2a22e64"),
        ("../origintime388/test_origintime388.py", "3d26c21db776365121444311923527a0a0a131bcd8ff3844573671c7dfda4048"),
        ("../origintime388/origintime388.patch", "211f1747531929509c2b8d504e6af0bf35615da4dc145694274779ca746e1dd8"),
    ]:
        if hashlib.sha256((folder / path).read_bytes()).hexdigest() != digest:
            parser.error(f"unexpected fixture file {path}")
    sys.path.insert(0, str(folder))
    from test_emptytime392 import PinnedEmptyBatchTest as Test, _details
    from test_origintime388 import PinnedSourceTest

    if getattr(Test, "__unittest_skip__", False):
        parser.error(Test.__unittest_skip_why__)
    Test.setUpClass()
    try:
        replay(Test(), _details, PinnedSourceTest.run_async)
    finally:
        Test.tearDownClass()
    print("OK  empty async origin 123456, owners 7/9, finished-only, disabled, unstamped fallback")


if __name__ == "__main__":
    main()
