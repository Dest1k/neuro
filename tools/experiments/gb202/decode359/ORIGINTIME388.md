# ORIGINTIME388 and passive phase coverage

24 December 2026. A scheduler batch can reach the logger with scheduler
statistics and zero output items. The asynchronous frontend then records
the callback without an `IterationStats` object. An origin timestamp carried
only in that object is lost, including on an otherwise stamped batch.

## Reproduction on CPU

All nine tests of the [prototype at f397918](https://github.com/Dest1k/neuro/tree/f3979180270100d233c088a477e9036333067c92/tools/experiments/gb202/origintime388)
passed with the [pinned sources](https://github.com/Dest1k/neuro/blob/f3979180270100d233c088a477e9036333067c92/docs/gb202-origintime388-20261224.md)
and msgspec 0.23.0. Five source hashes match the saved r43 manifest. The
synchronous frontend was verified only against the pinned upstream tree.
With the same environment and `NEURO_ORIGINTIME388_SOURCE`, run the
following in that prototype's directory to exercise the missing case.

```python
from test_origintime388 import PinnedSourceTest as Test

Test.setUpClass()
try:
    test = Test()
    batch = test.outputs()
    batch.outputs.clear()
    _, sink = test.run_async(batch, 64)
    assert batch.iteration_boottime_ns == 123456
    assert len(sink.calls) == 1
    scheduler, iteration, *_ = sink.calls[0]
    assert scheduler is batch.scheduler_stats
    assert iteration is None
finally:
    Test.tearDownClass()
```

The existing frontend wall timestamp follows receipt of the engine output.
The proposed BOOTTIME field dates scheduler assembly of a completed batch.
Neither establishes GPU execution intervals, overlap on individual ranks,
or client delivery. A future carrier must reach the logger on empty output
and keep the same origin across chunks of a given batch.

## Reading the first hardware comparison

Keep KIT1 unchanged for the passive run. With valid iteration details and
no iteration timestamp, bridge244 emits `details:no_timestamp`. The current
[reader](reader359.py) counts that kind separately even when context counts
are present. Report its count and share of all received packets from
`phases` and `packets` alongside prefill, mixed and decode counts. If there
are no packets, coverage is unknown. A callback with missing timing cannot
be assigned to a phase by interpolation. The counter alone does not identify
the cause of missing timing. Report iteration gaps and expiries separately.
Measure client impact independently against clean C as in [LIVEC386](LIVEC386.md).

This reproduction used a synthetic batch and the pinned frontend fixture.
The prevalence of empty output on the live service and any change in
inference performance remain unmeasured.

## EMPTYTIME392 follow-up

The [incremental patch](https://github.com/Dest1k/neuro/commit/b3a622d17c4bae439499a1e0611920586e6fd645)
copies the scheduler's existing BOOTTIME value to iteration details. All seven
pinned tests ran successfully. The empty-map attachment test compares two
values that can both be absent. [An additional replay](replay392.py) executes
the output-building tail of the patched scheduler with deterministic clocks
and a stub statistics factory. It distinguishes two paths.

| Input | Observation |
| --- | --- |
| Scheduler assembles no output items with logging and details enabled | Client zero receives the stamp 123456 through the async logger. IterationStats remains absent. |
| Core attaches details to a bare map without a scheduler batch | No origin. The attachment must not read the clock. |
| Two clients in either order | Only the first receives scheduler details. |
| Completion only for client 9 | Client 9 receives the same stamp. |
| Scheduler logging disabled | No origin and no BOOTTIME read in the assembly code. |

Each enabled assembly reads BOOTTIME once. The test value is synthetic.
Run with msgspec 0.23.0, the pinned vLLM tree in
`NEURO_EMPTYTIME392_SOURCE` and the fixture directory from the linked revision.

```sh
python -IB replay392.py /path/to/gb202/emptytime392
```

This closes the empty-output transport gap in the prototype for steps with
details. It does not change the KIT1 wire format or phase counters. The
stamp dates scheduler assembly. A client with no details cannot infer idle
time from silence. No GPU measurements or admission changes are implied.
