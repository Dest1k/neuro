# PASSIVE372 · When did the engine produce a group?

24 December 2026. **A change in a counter bounds publication. The time
of the engine event can be earlier.** Keep the passive comparison offline.
Do not use it to identify decode, start work or count TP4 overlap.

## What r43 records

The [source manifest](../../../../docs/inference-trace-20261218.md) matches
the five reviewed files byte for byte. The letters below refer to that table.

* K, lines 266–297. The default monotonic timestamp belongs to the entire
  EngineCoreOutputs batch.
* L, lines 879–935. The asynchronous consumer processes chunks and queues
  outputs before logging. It can yield between chunks or await cancellation.
  This path supplies no upper bound from batch creation to metric publication.
* T, lines 518–529 and 551–558, and J, lines 1270–1272 and 1286–1287.
  Generation tokens count new token IDs, including the first output.
  The latency histogram counts observations outside prefill. An empty
  update can contribute an observation without any visible text.
* O, lines 774–803 and 897–915. Statistics precede possible truncation
  at a stop string. Output buffering can also combine several updates.

Equal counts cannot establish a one-to-one pairing with DSpark groups.
For example, a visible group on the first step, a visible decode group
and an empty final decode step give two visible groups and two histogram
observations. Only the middle step belongs to both sets. Even a single
request with complete counters needs separate evidence of the mapping.

## A counterexample on one clock

The [research prototype](https://github.com/Dest1k/neuro/commit/6fa09c3199f5665138e759020d9dd71d0b06ad29)
passed its ten local tests. Grant its strongest assumption for this example,
an independently identified group. Both schedules produce the same observations.
All times are synthetic integer ticks.

| Engine event | Count at 10 | Increment | Visible at client | Count at 20 | Actual lag |
|---:|---:|---:|---:|---:|---:|
| 11 | 90 | 11 | 12 | 91 | 1 |
| 5 | 90 | 11 | 12 | 91 | 7 |

After subtracting the baseline the prototype returns 0–2 for both. The
second schedule violates that ceiling. The 10–20 bracket is compatible with
either engine time. Client delivery can even precede the increment.

## Conservative use

[publication372.py](publication372.py) takes two ordered, uncached reads
of the same source, counter and uninterrupted generation. Reset detection
requires an independent generation marker. The first absolute value supplies
a baseline. A positive delta is published between the **start of the earlier
read** A and **end of the later read** B, including read uncertainty. The
start of the later read alone can miss an update. A delta can span multiple
events. No change gives no evidence about outstanding work.

Only for an independently linked group on that same clock, visible at C,
the lag is at least `max(0, C - B)`. Its upper bound remains unknown.
If an independent maximum publication delay D is established, the upper
bound becomes `C - max(0, A - D)` in a shared nonnegative time domain.
The scrape interval and largest observed sample do not establish D.
Missing or incompatible evidence supplies no estimate. Exercise both
orderings and the bounded case with [the tests](test_publication372.py).

For the first live comparison retain the immediate gateway signal, the
engine batch timestamp, a local group ordinal after truncation, publication
and first useful delivery as separate observations. Keep only anonymous
timings and counts. Check clock conversion and loss before correlating them.
Report client stalls directly. Leave individual token latency unknown.
This review contains no live metric, GPU or pool measurement.
