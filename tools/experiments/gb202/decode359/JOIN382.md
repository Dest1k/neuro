# JOIN382 · Two-stream shadow decision

24 December 2026. **Keep the result passive.** The shorter final callback
cost more total CPU time on the longer synthetic sequences. No inference
request, GPU, miner, pool or live admission was involved.

## Observed gaps

[Kimi's coordinator](https://github.com/Dest1k/neuro/commit/5e7b6fdc47c5e007dacb23eda92200f5d15c8333)
passed all 12 original tests against the pinned Capture and Probe. It leaves
time conversion and matching each channel to its specification to the caller.
The positive fixture has send stamps 10 and 11 while both specifications
say 2. Both first text frames are received at 30. Even evaluating at 26
produced a decode proposal in an additional replay. The recorded payload
timestamps were 20 and 21. They do not establish when the dispatcher knew
both streams had progressed.

The original gap scan uses a list slice under a lock shared with revocation.
That slice also uses temporary space proportional to the retained history.
Both effects matter if a long stream starts well before its peer.

## Passive integration

[Shadow](shadow382.py) gives one ordered channel to each of two planned
streams. Use one serialized dispatcher for both channels, demand and expiry.
The caller binds each channel to its own client before any frames arrive.
The received S supplies the body-send stamp. A conflicting independent
stamp fails the observation. Each accepted T updates first, last, largest
closed gap and actual receipt time with one retained group. Feed the original
response to the existing delivery audit independently.

The second first-content callback consumes the only opportunity. Snapshot
assembly reads the already available controls and samples the decision clock
after assembly. A backwards clock, missing source or invalid slot closes
the observation. The unchanged Probe checks gateway, engine, pressure,
independent stop and all progress deadlines. A stale snapshot cannot be
retried on a later group. No callback waits for newer data.

The output is a historical classification only. Finish, loss, transport
closure and explicit revocation remain terminal even after classification.
The dispatcher must call revoke on demand, source loss and expiry without
waiting for a frame. The independent physical stop remains external.
The present client and reader do not supply a tested shared dispatcher.
The reader's monotonic source must be bounded in guest BOOTTIME before
use. A clock label alone cannot perform that conversion. Live integration
also needs arrival and loss evidence under actual scheduling delays.

## CPU timing

Python 3.14.4 on the development VM. Median of 31 alternating batches of
eight pairs after one warm-up. Input times are synthetic. Each timed prefix
feeds T frames on one stream. The last callback adds the second stream's
first T and includes the single Probe decision. Total includes the prefix
and last callback. Both exclude construction, S, socket I/O and controls
collection. The original fixture uses consistent S times for this comparison.
The rolling path also validates receipt ordering and invokes the sink.

| Earlier groups | Scan last µs | Rolling last µs | Scan total µs | Rolling total µs |
|---:|---:|---:|---:|---:|
| 1 | 10.762 | 8.663 | 13.863 | 11.488 |
| 32 | 14.588 | 9.400 | 25.238 | 33.725 |
| 200 | 17.013 | 8.775 | 80.875 | 123.725 |
| 4096 | 152.301 | 14.062 | 1683.257 | 2690.873 |

These are synthetic workloads, not the group counts at the decision in the
[seven paired controls](OPPORTUNITY380.md). They do not diagnose the earlier
managed hashrate gap. The next comparison needs time to actual revocation
and total cost on a matched request sequence.

## GAPCOST385

Gigachad's independent [C++17 accumulator](gap385.hpp) passed boundary,
terminal failure and reference checks on 1,048,576 generated events with
UBSan and optimization. The optimized median of 31 batches of 65,536
events was 2.04 ns per push and read with checks and checksum. This covers
only a serial integer accumulator. It excludes Python integration, clock
reads per event, delivery and the Probe. There is no synchronization for
multiple writers. No production change follows from this microbenchmark.

## Reproduce

Run in this directory with the original JOIN382 module at `$JOIN_SOURCE`.
The Python benchmark checks its SHA-256 before loading.

```sh
python3 -IB test_shadow382.py
python3 -IB bench382.py "$JOIN_SOURCE"
out=$(mktemp -d)
g++ -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g -fsanitize=undefined \
    -fno-sanitize-recover=undefined gapcost385_test.cpp -o "$out/check"
"$out/check" --bench
g++ -std=c++17 -Wall -Wextra -Werror -pedantic -O3 -DNDEBUG gapcost385_test.cpp -o "$out/opt"
"$out/opt" --bench
```
