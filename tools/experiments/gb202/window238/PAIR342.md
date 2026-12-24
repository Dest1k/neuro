# PAIR342 · thermal stop before restricting access

On 24 December the first stock check on GPU0 reported **91 °C** against
a **90 °C** ceiling. The monitor recorded no previous successful sample.
The call took 43.713 ms of its 250 ms budget and reported no thermal flags.
The temperature alone tripped the guard. Keep that guard unchanged.

A54 had armed independent recovery and obtained both readiness records.
The exception occurred at monitor.start before the guest recorded its
cutover intent. The operator had already issued A54, which remains spent.
There was no maintenance interval, HOLD, test request or delivery.
B65 was never prepared or issued. **There is no hardware comparison for
SELECT336** and no measurement of its effect on pause, throughput, pool
credit or inference quality.

## What the archive establishes

The four readings 87, 87, 87 and 88 °C are successive maxima across all
cards. They do not identify which device produced each peak. The readings
fall inside a probe bounded by two gateway observations on the guest clock.
The final thermal reading has no individual timestamp. At the recorded
abort it was between 25.644 and 29.589 seconds old, rounded to milliseconds.
The calendar call ended 14.749 seconds before the abort. These bounds cannot
establish a per-card temperature slope or a cause for the rise.

Stage, ready and launch commands occupied 49,516, 40,136 and 12,134 bytes.
From guest ready to the entry stamp, record and launch reply the elapsed
times were 1,773.196, 2,459.085 and 2,501.562 ms. The limit was 6,000 ms.
Sender timings have a different clock origin.

Both independent observations recorded an open gateway and HTTP
200/200/401. The revision stayed at 46. Refused and unknown counts held
at 34 and 3. The final check confirmed configuration C ready, protections
active, stock mining under normal management and no pending action.
The operator archived 33 files, removed all 33 temporary files and
released the slot. The result inventory covers 17 files and binds 89
files in the closed leg.

## Which state carries forward

The prelaunch evidence explicitly records that no window opened. An absent
baseline alone cannot prove this. The ordinary closure has no no_window
field. Keep it intact. Use the verified A54 return for the configuration,
including its quiet observation and its later observation with demand.
Use B64 only for the expiry of the last real interval, following the signed-off
worker return and baseline digests. The original guest clock, instance,
revision, generation and freshness checks still apply.

[INTERVAL348](interval348.py) exercises that selection on an offline copy.
[The tests](test_interval348.py) reject stale clocks, unknown delivery,
contradictory recovery data and broken links. No operation, live configuration
or timer is produced. Before another comparison evaluate a fresher thermal
observation while admission is open and estimate how many usable windows
a proposed margin would exclude. Do not infer safety from a preflight peak.

## Independent CPU experiment

[PREFIXCOST347](prefixcost347.py) keeps ordered resume updates and validates
progress in a single pass. It preserves integer conversion order on wrong
field counts. The duplicate-key test accepts repeated whitespace, preserves
the second update on a timestamp regression and excludes the later update.

[Local replay](replay_prefixcost347.py) used the four B64 prefixes in each
epoch and a separate case with an invalid line appended to each prefix.
All six execution orders ran once for warmup and four times for measurement.
[Raw paired times](prefixcost347-local.json) cover only the local parser
and observation of its output. The table gives medians in milliseconds.

| Input | Reference | PROGRESS344 | PREFIXCOST347 | Faster than 344 |
| --- | ---: | ---: | ---: | ---: |
| Epoch 1, 236,488 bytes | 2.292 | 1.474 | 1.567 | 5/24 |
| Epoch 2, 237,780 bytes | 3.280 | 2.201 | 2.484 | 3/24 |
| Epoch 1, synthetic late error | 2.007 | 3.192 | 1.497 | 24/24 |
| Epoch 2, synthetic late error | 1.953 | 3.337 | 1.538 | 24/24 |

Avoiding the second pass helped on every synthetic error pair. Keep
PROGRESS344 as the valid-input candidate. Neither parser has been deployed.
Keep both changes separate from the pending SELECT336 comparison.
