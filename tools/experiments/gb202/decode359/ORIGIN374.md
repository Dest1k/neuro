# ORIGIN374 · counting a step and the output it produces

24 December 2026. **Keep the batch timestamp and measure formation
separately.** The observer cannot yet certify a bounded delay to the client.
This was a CPU replay. There was no vLLM installation, request, restart,
GPU trial or measurement of simultaneous work.

## What survives truncation

The [r43 manifest](../../../../docs/inference-trace-20261218.md) identifies
the reviewed sources. In K, lines 266–297, the timestamp belongs to the whole
batch. L, lines 879–935, passes it through the output slices. In O, lines
774–800 and 1015–1019, the statistics use the request's prefill flag before
it is cleared. The optional prefill metadata can be absent on that step.

The processor trims surplus tokens at a local stop string (O, lines 823–833
and 897–915). The local finish reason can change while the original core
object still has none. With DELTA buffering, the formatter can withhold an
output and carry those tokens into a later one (O, lines 371–392).

The following synthetic replay uses one choice and a stream interval of four.
The detokenizer fixture keeps one of the last three tokens at a local stop.

| Step | Incoming | Kept this step | Formed for handoff | Finished |
|---|---:|---:|---:|---|
| First, prefill flag set | 1 | 1 | 1 | No |
| Intermediate | 2 | 2 | No output | — |
| Stop string | 3 | 1 | 3 | Yes |

Reading only the last core object would give one token and miss completion.
The extra two came from the intermediate step. The final output also produced
one engine abort request for cleanup. Both the returned-list and queue
branches preserved the formed sizes and finish flags with the observer on
and off. The queue branch uses a recording sink before any merge.

## Coverage and loss

The [original prototype](https://github.com/Dest1k/neuro/commit/93ea23a5fac35668fae1f1080f519c8fe72b4b38)
passed its 13 tests. These additional cases limit what can be inferred.

| Input to the prototype | Observed outcome |
|---|---|
| Offer, transmit and mark each event visible in order | Event 33 overflows the default queue. The public path never removes the previous 32. |
| Offer the final event but deliver only its predecessor | The visible prefix returns `bounded`. |
| Mark the same predecessor visible twice | Both entries have event ID zero and the result still says `bounded`. |
| Pass a copy with a changed count to transmit and visible | The copy can be linked even though the offered count differs. |

[emission374.py](emission374.py) has a narrower purpose. Each run has its own
fixed slots and a bounded queue on one event loop. The consumer removes each
immutable row once. The capture keeps counts and times without text, token
IDs or request IDs. A buffered step has no formed count. An empty output
has count zero. At each emission the count must equal all retained tokens
since the previous emission. Loss invalidates the run without blocking output.
Formation is complete only after every slot finishes and the queue drains.
Two synthetic streams with 512 steps each drained through capacity one.

The replay assumes intact call coverage from the first step, preassigned
slots, one choice, DELTA and ordinary non-resumable input. It cannot detect
an omitted call with no effect on counts. It cannot prove successful
inference, dequeue, delivery, individual token timing or GPU activity.
The real collector can merge two outputs before the generator reads them
(O, lines 53–79, L, lines 789–802). A client observation is still required.
Keep the immediate gateway signal and independent recovery unchanged.

## Reproduce locally

Set `NEURO_R43_OUTPUT_PROCESSOR` to file O from the manifest and run
`python3 -IB -m unittest discover -s tools/experiments/gb202/decode359 -p test_emission374.py -v`.
The pinned cases verify the file SHA before loading four methods in memory.
They exercise the original processing loop, trimming, formatter and completion
builder with synthetic dependencies. They leave the source unchanged. Without
the file, only the standalone accounting tests run.
