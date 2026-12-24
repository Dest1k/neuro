# COALESCE376 · what the generator reads

24 December 2026. **In the isolated replay, two formed DELTAs of two
and three tokens produced one generator output of five.** The same output
reached the generator after the observation budget ran out. This checks
dequeue and a synthetic generator. No client, model, GPU or pool took part.

## What changed in the test

The [initial prototype](https://github.com/Dest1k/neuro/commit/3e1dbf14a698debbb8a0f12a23900ef6368aceaf)
passed its 12 tests. Its collector constructor received a namespace in
place of the DELTA enum value, leaving `aggregate=False`. The substitute
merge method concatenated values regardless of that flag. Its packet
required `generation` and `new_token_ids` on the outer object. The r43
formatter produces a choice with `outputs[0].token_ids` and a request
completion flag. See [the pinned manifest](../../../../docs/inference-trace-20261218.md),
source O lines 459–473 and 516–526.

Two other cases limit interpretation of those tests.

* With a pending limit of one, the wrapper rejected the second packet
  before calling the native producer. Only two tokens remained and the
  final flag was missing. This would risk lost output if used inline.
* Calling the visibility method twice for the same 2+3 span counted ten
  tokens. An unread final packet could still leave the result bounded.

The [STEPYIELD1 harness](../../../../docs/gb202-stepyield1-20261219.md)
already exercises the pinned asynchronous generator. The saved r43 snapshot
lacks the merge method. For comparison the [new tests](test_collector376.py)
load just [RequestOutput.add from upstream df3bd094](https://github.com/vllm-project/vllm/blob/df3bd094/vllm/outputs.py#L209-L253).
The reference file SHA-256 is
`202786186b380c780aa8056cad8641bd93c922002f443eef59acaf658043945b`.
Equality with the deployed MoET implementation remains unverified. In this
reference, disabling aggregation replaces the same choice, producing three
tokens in the control case. Enabling aggregation gives five.

## Observation boundary

[collector376.py](collector376.py) uses one observer per synthetic DELTA
stream. The native collector performs each operation exactly once. Counters
update after a successful put. Both immediate and awaited reads return the
native object or propagate its exception. One immutable span records the
most recent read, with inclusive input ordinals, count and finish flag.
The observer stores no text, token IDs or request IDs in that record.
It has no input for externally supplied visibility events.

The first read waited for one token. The next read took two already
queued packets together. The final flag remained set. Matched runs with
observation disabled, enabled and deliberately overflowing yielded the
same lengths and finish flags. Additional tests cover independent streams,
empty termination, pending close, cancellation, errors and the stream
marker. Failed observation invalidates the trace. It cannot grant work.
The generator can skip a marker and downstream code can buffer or omit
content. Check useful text at the client separately.

## Local CPU cost

CPython 3.14.4 on the development VM. Each sample covers 5,000 cycles of
one or two puts followed by one immediate read. Three repetitions of all
six execution orders give 18 paired samples. Packet construction and GC
are outside the measured region. Times are medians in µs per cycle. The
last two columns use paired differences.

| Puts | Native | Counts | Timed | Added, counts | Added, timed |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.116 | 0.695 | 17.353 | 0.580 | 17.240 |
| 2 | 0.904 | 1.974 | 28.304 | 0.968 | 27.391 |

Keep counts as the default. The optional clock samples each put and read.
These differences include the Python observer and clock path on this VM.
They cannot account for earlier miner timings or predict service latency.

## Reproduction

Use the four STEPYIELD1 files in their original layout. Set
`NEURO_R43_OUTPUT_PROCESSOR` to file O and `NEURO_UPSTREAM_OUTPUTS` to
the upstream reference file. Both sets of inputs are hash checked. Without
both inputs the integration tests skip. From the repository root run
`python3 -IB -m unittest discover -s tools/experiments/gb202/decode359 -p test_collector376.py -v`.
Run this optional benchmark as a separate Python process from the same directory.

```python
import gc
import statistics
import sys
from itertools import permutations
from time import monotonic_ns, perf_counter_ns
sys.path.insert(0, "tools/experiments/gb202/decode359")
from test_collector376 import HandoffTests, packet, replay, observed_collector

HandoffTests.setUpClass()
case = HandoffTests()
c = case.trial()
base = c.collector
tap = c.scope["RequestOutputCollector"]
timed = observed_collector(base, replay.MARKER, clock_ns=monotonic_ns)
N = 5000

def sample(cls, width):
    q = cls("delta", "synthetic")
    items = [packet(case.packet_type, 2) for _ in range(N)]
    tail = packet(case.packet_type, 3)
    gc.collect()
    gc.disable()
    try:
        start = perf_counter_ns()
        for item in items:
            q.put(item)
            if width == 2:
                q.put(tail)
            out = q.get_nowait()
        elapsed = perf_counter_ns() - start
    finally:
        gc.enable()
    assert len(out.outputs[0].token_ids) == (2 if width == 1 else 5)
    if cls is not base:
        assert q.loss is None and q.last_span.last == N * width - 1
    return elapsed / N / 1000

for width in (1, 2):
    variants = (base, tap, timed)
    for cls in variants:
        sample(cls, width)
    runs = []
    for order in list(permutations(variants)) * 3:
        t = {cls: sample(cls, width) for cls in order}
        runs.append((t[base], t[tap], t[timed], t[tap]-t[base], t[timed]-t[base]))
    print(width, [round(statistics.median(col), 3) for col in zip(*runs)])
```
