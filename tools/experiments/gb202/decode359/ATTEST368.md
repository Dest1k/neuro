# ATTEST368 · what the TP4 trace can establish

24 December 2026. CPU fixtures only. No inference switch, GPU trial, measured
hash rate or accepted pool work. The first passive r43 observation does not
depend on SM evidence.

## Reproduction on the research branch

I checked [258901f](https://github.com/Dest1k/neuro/commit/258901f56ae8c850b6ec34a8e12617bad9f127db)
against its immediate parent `ac35668`. All 13 tests passed. The pinned
[kernel calculator](kernels359.py) has SHA-256
`acddf2b3757bc1c1d852917e831ac5e67cb824d84a9abef2cc73519fa93bcfb7`.
The 5 ns counterexample is fixed for evidence carrying only a duration.
Use the test helpers at that exact commit to reproduce the additional cases.

| Synthetic observation | Classifier at 258901f |
|---|---|
| Overlap [10, 15) ns, only 5,000 ns claimed | unknown |
| Matching SM intervals [10, 15) on four ranks | confirmed |
| Device overlap [5, 90), separate SM windows [10, 12), [20, 22), [30, 32), [40, 42) | four individual confirmations, joint unknown |
| Exchange GPU UUIDs on ranks 0 and 1 before summarizing, keep original evidence | unchanged summary, confirmed |
| Replace kernel IDs by two unrelated names | confirmed |
| Keep [10, 15) and also claim 5,000 ns | confirmed |
| Remove rank 3 from an already computed summary, leave the aggregate intact | confirmed |
| Set a rank's evidence row to null | AttributeError |
| Two disjoint windows common to every rank | joint unknown |

Run this excerpt from the repository root at the research commit.

```python
import sys
sys.path.insert(0, "tools/experiments/gb202/coincide365")
from test_coincide365 import Coincide365Tests, trace, decode, kraken

Coincide365Tests.setUpClass()
case = Coincide365Tests()
cards = trace(decode(0, 100), kraken(10, 15))
before = case.summarize(cards)
evidence = case.sm_evidence()
expected = case.identity_kwargs()
a, b = cards["0"], cards["1"]
a["uuid"], b["uuid"] = b["uuid"], a["uuid"]
after = case.summarize(cards)
print(before == after, case.classify(
    after, hardware_evidence=evidence, **expected)["hardware"])
```

## Decision for the live experiment

Keep the per-rank and common device-time bounds from the original capture.
Preserve the rank-to-device map, context generation, event identities, clock,
decode and digest at capture time. The reduced summary loses that information.
Agreement between two labels supplied later cannot recover it. Leave SM
co-residency unknown without an independently bound observation. For multiple
windows, intersect the unions per rank. A single intersection across every
window can erase real common time. Keep pool credit separate.
