# Verified-share processing after test.14

## Checkpoint cost after an early hit

The compact worker reserves up to 32 slots before each scan. A found
share, send intent or response replaces speculative coverage with a
snapshot of the real prefix. Previously the worker then wrote the entire
checkpoint again for every remaining miss. If the first attempt won
that could cost another 31 synchronous file replacements.

The new worker tracks which real slots were reserved as a group. When
speculative coverage is gone, it can defer a grouped miss if another
grouped slot in that series is still running. All those reservations
already exist on disk. A crash consumes in-flight slots as interrupted.
The last completion after loss of coverage publishes the settled state,
and a disconnect flushes pending misses. A later reserve must still
obtain its own coverage. Neither the file format nor the maximum window
of 512 consumed attempts changes. The flags are process-local.

Found shares, intent before sending, ACK, rejection, uncertainty, discard,
error and cancellation retain their synchronous writes. The production
worker uses one ledger writer under its existing mutex. It does not hand
proofs to a second verification thread.

### Reproduction

Build the CPU-only target `neuro_miner_ledger_test` in Release mode and
run it with no arguments first. For the timing control, build the same
test driver in a separate tree against the test.14 ledger at c0b8ba2.
Only use the timing option there. Its normal tests detect the old
behavior at the first intermediate miss. Run the new and control test
binaries with `--time-hit-tail` in the order shown below. This generates
a fresh temporary checkpoint for each observation. It measures only the
remaining misses after the hit has been recorded, sent and acknowledged
in the ledger. It does not contact a pool, run CUDA or build proofs.

Windows x64, same laptop and temporary volume. Each entry is the median
of nine observations in milliseconds. One run leaves 31, 16 or one
already reserved miss to complete according to the zero-based hit index.

| Order | Ledger | Hit 0 | Hit 15 | Hit 30 |
|---:|---|---:|---:|---:|
| 1 | New | 0.973 | 1.070 | 1.081 |
| 2 | Test.14 | 30.866 | 15.240 | 0.774 |
| 3 | Test.14 | 28.361 | 15.974 | 0.821 |
| 4 | New | 1.131 | 0.995 | 0.998 |

The single remaining miss still costs a write. The benefit is largest
when a share arrives early in a group. Under normal pool difficulty,
infrequent shares limit the effect on sustained mining rate.

The regression tests reopen copies of a live 32-slot checkpoint after
a hit, a pending intent, an ACK and the final miss. They check the exact
consumed prefix, the uncertain count, replay rejection and coverage of
the next reservation. A mixed group also checks ungrouped writes, a
clean disconnect, out-of-order completions and an interrupted send.
