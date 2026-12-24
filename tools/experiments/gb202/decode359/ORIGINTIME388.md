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
