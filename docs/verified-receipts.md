# Counting verified Pearl solutions

One Windows RTX 5080 Laptop GPU on an exclusive lease. All runs used the
same v3 header and target of 2^210, a fresh ephemeral loopback endpoint,
and a dummy account. Two 62-second samples per program bracket one another.
Each timer started when the job was sent. A frame had to arrive within
the window and obtain an independent pass offline. No external pool
credits are inferred. Clocks, fan policy and power limits were untouched.
The NEURO program was v0.4.0-test.4-b9bcc74, SHA-256
66c381be06698a19db81a325d2f41c80faa0c2aa6364225cd246f08110d799b7,
using --wide. The reference was SRBMiner-MULTI 3.9.2, intensity 31,
CPU disabled. Use only a host with one GPU reserved for the trial.

| Order | Miner | First receipt, s | Verified | Unique A roots | In final 50 s |
|---:|---|---:|---:|---:|---:|
| 1 | SRBMiner | 10.3228 | 85 | 51 | 83 |
| 2 | NEURO | 1.3292 | 47 | 47 | 36 |
| 3 | NEURO | 0.9990 | 34 | 34 | 30 |
| 4 | SRBMiner | 11.8284 | 64 | 44 | 62 |

The independent upstream verifier accepted 230/230. All were distinct
across runs by both matrix roots and both selected row sets. SRBMiner
can find multiple solutions on the same pair of matrices. Rejecting
repeated A roots there would undercount. Actual submission times and
verification summaries are in [verified-receipts.json](verified-receipts.json).
Synthetic compressed proofs are retained outside Git.

NEURO produced 81 solutions versus 149 for SRBMiner. As a sensitivity
check chosen after seeing startup times, discarding the first 12 s
of **both** miners leaves 66 versus 145. This reinforces the direction
of the rate gap. A solution count is noisy. Each carries about 2^46
expected MACs at this target. The implied full-window estimates are
46.0 and 84.6 TH/s, or 46.4 and 102.0 over the last 50 s. These
figures include proof overhead and sampling variation. They cannot
be substituted for sustained counted MACs or for earnings on Kryptex.
Parity remains open.

## Reproduction

The capture commands below reproduce the job and timing of the original
four trials. They use the checked-in wrapper extracted from the trial
driver. It adds a checksum argument, validates frames and drains the
worker at the end of the measured interval. The local ACK only records
a receipt. Use fresh directories, one active GPU worker at a time,
a process-tree watchdog and the usual host GPU lease. Do not mix the
two programs in a shared working directory. SRBMiner can make its own
network calls independently of the supplied local endpoint.

```sh
python -IB tools/capture_panel_receipts.py --engine srb --miner "$SRB" --sha256 "$SRB_SHA" --capture-dir S1
python -IB tools/capture_panel_receipts.py --engine neuro --miner "$MINER" --sha256 "$NEURO_SHA" --capture-dir N1
python -IB tools/capture_panel_receipts.py --engine neuro --miner "$MINER" --sha256 "$NEURO_SHA" --capture-dir N2
python -IB tools/capture_panel_receipts.py --engine srb --miner "$SRB" --sha256 "$SRB_SHA" --capture-dir S2
```

Copy only the capture directories to the offline Linux checker host.
The pinned checker is built from upstream
0dbdb2ffd8b81193a5079bb67a59aecc10ad501c. Check the build identity in
`tools/verify_panel_receipts.py`. Each proof is rehashed, decoded,
checked against its geometry and passed to the official binary via
standard input. The Linux checker requires an accessible /dev/stdin.

```sh
for trial in S1 N1 N2 S2
do
  python -IB tools/verify_panel_receipts.py --verify-dir "$trial" --reference "$CHECKER" || exit 1
done
```

## Capture limits and shutdown, 18 December 2026

The local clock starts immediately after sending the job. A frame's
timestamp comes from the read that receives its terminating newline.
Only frames in `[0,T)` enter the proof set. Frames received at or after
`T` can still consume an acknowledgement slot. NEURO allows up to seven
extra seconds for reading outstanding frames. Its process timer is
`T + 3` seconds including startup and shutdown. SRBMiner has no extra
read period, but a read begun before the cutoff can finish after it.

The [synthetic test](../tests/test_capture_panel_receipts.py) uses a
20-second clock, distinct IDs and simulated frames. The last in-window
frames arrive at `T − 1 ns`, the late frames at exactly `T`.

| In window | Late | ACKs sent | Capture result |
|---:|---:|---:|---|
| 384 | 128 | 512 | 384 receipts saved for independent verification |
| 384 | 129 | 512 | Frame 513 rejected, no timing file |
| 385 | 0 | 384 | Receipt 385 rejected, no timing file |

Run `python3 -IB -m unittest discover -s tests -p test_capture_panel_receipts.py`.
These are boundary cases. They establish neither an overflow on hardware
nor a verified solution rate. Keep a failed trial and its reason separate
from performance estimates. Never count leftover files from a partial
capture. Finish shutdown before starting the next process, since the
timestamp overlap check covers only the nominal measurement window.

For a mirrored comparison, pass all directories in launch order to a
single [verification](../tools/verify_panel_receipts.py) using repeated
`--verify-dir` arguments. This also rejects duplicate solutions across
the saved captures. Late frames have no saved proof to compare. Apply
the same time range to both engines, including startup for the primary
estimate. Local ACKs and pool credits are separate measurements.

## Additional release checks

A separate 116 s run of test.4 on the EU endpoint of Kryptex completed
178414 attempts on two jobs. One solution was found, submitted and
acknowledged, with zero rejections, stale shares or unanswered submissions.
A preceding invocation specified 155 seconds. That release silently
ignored the out-of-range value and its outer watchdog stopped it. There
was no final counter record for that invocation. Exclude it from results.

The follow-up Windows build with strict bounds has executable SHA-256
39668e9a0239b1074ca8d4ac8e2f592d08152b4c7a71e3e6d91c757131171801.
A separate wrapper check used 23-second jobs. The offline tool accepted
12 NEURO and 13 SRBMiner solutions. These smoke tests were excluded
from the four 62 s samples. The capture wrapper allows 20 to 117 s
for NEURO, leaving three seconds for startup and shutdown within the
120 s worker limit. The wrapper runs in an external bounded test job
and is not part of ordinary mining.

The packaged v0.4.0-test.5 wide launcher then ran against Kryptex EU
with a 119 s timer. It completed 181818 attempts and 11915624448
tiles on six jobs. One solution was submitted and accepted, with zero
rejections, stale shares or unanswered submissions. Including startup and
exit the supervised process lasted 121.706 s. This result is independent
of the [subsequent standalone batch trials](batch-scan.md).
