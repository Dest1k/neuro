# VISIBLE378 · How much progress does a usage counter establish?

24 December 2026. Offline review of [Kimi's prototype](https://github.com/Dest1k/neuro/commit/d56d3784ef882e9f20c91dc813c0cb37b844ad1f).
Its 13 tests passed. Keep the token accounting check. The exact number of
processed outputs and the first useful text require separate evidence.

## What the counter can distinguish

Use one synthetic stream with one choice, DELTA output and continuous usage.
Bind the complete ordered ledger to this stream and generation **after**
[collector merges](COALESCE376.md). The inputs are the lengths of the token
lists entering the chat generator. Engine steps can have different boundaries.
At each sample the compatible output counts are all prefix lengths whose
sum equals the reported counter. Include the empty prefix. With nonnegative
lengths these matches form one interval.

| Output sizes | Counter | Compatible output counts |
|---|---:|---|
| 2, 0, 0, 3 | 2 | 1 through 3 |
| 0, 2 | 0 | 0 through 1 |
| 2, 3 | 4 | none |
| 2, 3 | 5 | 2 |

The prototype chooses the upper endpoint for zero-size steps. This can
overstate progress. A count of four in the third row is incompatible with
that complete generator ledger. Treat the mapping as unknown. Do not assign
two tokens to a partially observed second output.

[prefix378.py](prefix378.py) indexes both endpoints in one pass. Each
sample is an independent counter observation. A final total checks the
ledger sum without moving earlier observations forward. Require separate
identity, ordering, clock, loss and coverage checks before use. A matching
clock name alone cannot reject a backwards timestamp. Neither the prototype's
prefix function nor this arithmetic helper validates timestamps.

## Two independent replays

The pinned r43 chat generator increases the count by the length of the
current token list before it can suppress an empty parser result
(`serving.py` lines 689–754 and 844–881, SHA-256
`a8675c76040bc4e7703415a175f092ebf45855b8207a803740d9dda6496c58b5`).
With synthetic inputs of sizes 2, 0, 0, 3 and a fixture parser suppressing
empty deltas, the choice counters were 0, 2, 5. Suppressing the first
nonempty delta as well produced 0, 5. Both ended with a final usage of 5
and DONE. The same total permits different visible histories.

Separately, the [staged client](stage359.py) received a role, reasoning
and content with counts 0, 2, 5. Reasoning arrived at fixture tick 21.
The first nonblank answer arrived at tick 22 in both runs. With a finish
reason on that content, the tap emitted only Z at 22. With the finish in
a later message it emitted T at 22 and Z at 23. Both passed the content
digest and final usage checks. Z preceded DONE. For the pilot use
`content_first_ns` for answer latency and keep reasoning separate.
An answer can have useful content and no live T. The tap requires strictly
increasing progress even where the client accepts equal counts.

These are synthetic CPU observations. They provide no individual token
times, live decode interval, GPU overlap, service quality or pool credit.
No client, gateway, observer or experiment admission rule changed.

## Reproduce

Set `NEURO_R43_STREAM_ROOT` to the STEPSTREAM1 source root containing
`api`, `extraApi` and `defaults`, and `NEURO_CLIENT_DIR` to the directory
containing the pinned client and caller. The two integration tests skip
when their respective inputs are absent. With Pydantic 2 and assertions
enabled, run from the repository root.

```sh
python3 -IB tools/experiments/gb202/decode359/test_prefix378.py -v
```
