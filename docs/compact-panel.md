# Compact standalone scan

On the 5080 Laptop GPU the 1536×5120 panel uses a grid of 40×12
blocks on 60 SMs. It keeps the 8×16 tile, K=4096, rank 128, zero-B
and the 64-attempt signal sequence. Each attempt scans 61440 tiles,
or 32212254720 MACs. The row-first kernel has to cover all 12 block
rows. Rounding down to one stripe of eight would omit 512 rows.

| Allocation | 1024×8192 MiB | 1536×5120 MiB |
|---|---:|---:|
| Signal A and noisy A | 8 | 12 |
| Noisy Bt | 32 | 20 |
| Transcript | 8 | 7.5 |
| Uniform and pairs | 0.15625 | 0.21875 |
| Total excluding 32 bytes of indices | 48.15625 | 39.71875 |

The requested buffer sizes fall by 17.5%. CUDA allocation granularity,
contexts, Windows display memory and driver reservations are outside
this table. Both profiles reuse one panel in a [batch](batch-scan.md).
Host staging remains 32 KiB.

## Screening

One GPU, ordered 14 s samples with target one. Each column gives
the configured rate in TH/s. A separate local capture at the easier
target yielded two independently verified results per new field.

| Field | Forward | Reverse | Mean |
|---|---:|---:|---:|
| 1024×8192 | 60.336 | 62.064 | 61.200 |
| 1536×5120 | 64.979 | 66.081 | 65.530 |
| 2560×3072 | 62.602 | 63.302 | 62.952 |
| 3072×5120 | 64.351 | 65.161 | 64.756 |

Only the 1536×5120 option advanced to release testing. A separate
experiment initialized both signals with the byte 64 before random
row replacements. Two ordered pairs at 1536×5120 gave 63.426,
66.948, 64.114 and 65.702 TH/s over 24 s each (zero, 64, 64, zero).
The direction was inconsistent. Keep the ordinary zero-B profile
and its existing proof builder. The alternative stayed in local
test builds.

## Use and recovery

Close the existing worker. With the usual 1024² CUDA profile, run
`start-compact.bat` or `neuro-miner.exe --compact --batch`. The
override leaves the personal file untouched and appends `.compact1536`
to its journal path. An explicitly configured 1536×5120 profile uses
`--batch` and its own configured journal. Neither mode accepts an
inference controller. Use the ordinary controlled launcher instead
on a shared card. For rollback, press Q, wait for exit and launch
the previous version with its previous profile and journal.

## Reproduction on a dedicated GPU

Run one worker at a time under a bounded supervisor and an exclusive
GPU lease. Use separate empty directories. The arithmetic probe can
run from a CUDA build tree. Proof verification can run on a different
host and uses the pinned official checker.

```sh
neuro_fullk_probe --device 0 --panel-rows 1536 --panel-cols 5120
python -IB tools/test_miner_loopback.py --miner "$MINER" --backend cuda --compact --batch --rollover --capture-dir "$DIR" --timeout 100
python -IB tools/test_miner_loopback.py --verify-dir "$DIR" --rows 1536 --cols 5120 --rollover --reference "$CHECKER"
python -IB tools/capture_panel_receipts.py --engine neuro --miner "$MINER" --sha256 "$NEURO_SHA" --compact --batch --seconds 62 --capture-dir "$SECOND_DIR"
python -IB tools/verify_panel_receipts.py --verify-dir "$SECOND_DIR" --compact --reference "$CHECKER"
```

## Windows build validation

The tested executable SHA-256 is
`2d182e025901de24d579b1de0f96c0ae08d420654a0e818d04af957cb4123dd7`.
The full on-device probe on the 5080 Laptop GPU agreed with the independent
CPU implementation on 7864320 final values and 1966080 transcript words.
The run with no final store also matched the entire transcript. All 66
distinct captures across the 64-attempt boundary passed the pinned
independent verifier. The CPU suite checked the actual non-power-of-two
commitment lengths, including transitions to new seeds. The Linux host
suite passed 25 tests and the Windows subset passed 13 tests.

On identical v3 loopback input and target one the same candidate completed
these 41 s trials. Measurements include preparation, durable search state,
GPU scans and downloads. No qualifying solutions were expected at this
target. Wall rates also include process startup and shutdown.

| Order | Field | Attempts | Elapsed s | Wall TH/s | Configured TH/s |
|---:|---|---:|---:|---:|---:|
| 1 | 1024×8192 | 75480 | 43.697 | 59.351 | 63.255 |
| 2 | 1536×5120 | 82409 | 41.320 | 64.245 | 64.746 |
| 3 | 1536×5120 | 86648 | 42.227 | 66.098 | 68.076 |
| 4 | 1024×8192 | 78792 | 42.110 | 64.291 | 66.031 |

The configured means were 64.64 and 66.41 TH/s (+2.7% compact).
Both adjacent pairs favored the smaller footprint. The difference
is small compared to run-to-run spread. Retain both profiles.

```sh
for opt in "--wide --cols 8192" "--compact" "--compact" "--wide --cols 8192"
do
  python -IB tools/bench_panel_rate.py --miner "$MINER" --seconds 41 --batch $opt
done
```
