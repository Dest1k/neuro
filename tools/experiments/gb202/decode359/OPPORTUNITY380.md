# OPPORTUNITY380 · Two streams in seven completed comparisons

24 December 2026. **Keep the 192-token synthetic output and launch both
clients together for the first observer control.** The preserved client
records show a common interval in all 14 legs. No need to lengthen the
requests or add a new HOLD run to look for one. Measure actual body-send
spacing alongside the scheduled offsets.

## Measurements

[Raw differences in ns](client380.csv) cover the seven linked pairs from
[THERMAL346](../window238/THERMAL346.md). The columns with signed differences
use slot 2 minus slot 1. A is clean inference. B uses full yield.
Each of the 28 synthetic responses passed its digest check with 371 input,
256 cached, 192 output and zero reasoning tokens. Both slots used the same
profile. The guest clock is CLOCK_BOOTTIME throughout each leg.

| Observed quantity, ms | A range | B range | All 14 median |
|---|---:|---:|---:|
| Absolute client start difference | 0.691–2.506 | 0.238–6.025 | 1.295 |
| Absolute body-send completion difference | 186.887–201.203 | 246.256–349.806 | 223.730 |
| Absolute first useful text difference | 493.453–575.324 | 512.669–736.615 | 560.949 |
| Later first useful text to earlier finish reason | 360.252–427.565 | 360.926–394.412 | 377.406 |

Five pairs reversed which slot finished sending first. Both slots used the
same input, so a reversal alone does not establish a difference in service.
The spacing ranges for A and B do not overlap. The client send timestamp
does not identify when the engine admitted a request. Separate dispatch,
body send and admission in the next matched control before attributing a
latency difference to compute contention.

## Limits of the reconstruction

[Kimi's model](https://github.com/Dest1k/neuro/commit/95d00597cb624303075855a7a152a33fcb072d30)
separates a numerical interval from hardware evidence. Its 12 tests passed.
Two identical records can still produce a positive interval. An end at 25
and evaluation at 30 with zero uncertainty produced an upper bound of −5
and an unknown status. [The replay](replay380.py) requires separate ordered
slots and clamps both duration bounds at zero. With uncertainty of five
units at each endpoint that example covers zero through five units.

For these archives, each first nonblank answer matched a unique increasing,
positive usage sample strictly before finish. The earlier finish reason
preceded final usage and DONE. These are the boundaries where the staged
client would have emitted T and Z. The reconstructed interval also matched
the recorded content overlap independently for each leg. These clients
did not record tap reception or enforce the experimental deadlines.
Other closures or earlier revocations can shorten the available time to zero.

In the planned observer control, retain relative times for both first
accepted T frames, the fresh gateway and engine samples **after both**
first texts, decision, earliest stop and reason. Require two actual
generation requests, no waiting or prefill and both progress deadlines
under [probe359](probe359.py). Expiry and demand revocation stay independent.
Never use a future finish time for a live decision. Compare remaining time
with measured launch and yield costs. The archive establishes no positive
lower bound on time available to the GPU, simultaneous device execution,
hashrate during decode or pool credit.

## Offline reproduction

With the closed SCALE26 archive in `NEURO_SCALE26`, run from this directory.
The reader checks the preserved client and exit hashes, operation closure,
pair linkage, response order and recorded relative timestamps. It exports
only leg names and differences. The archive tests skip without that input.

```sh
python3 -IB replay380.py "$NEURO_SCALE26" | diff -u client380.csv -
python3 -IB test_replay380.py -v
python3 -IB test_reconcile379.py -v
```
