# Personal miner 0.4.0 test builds

On a dedicated Windows GPU with the standard 1024² CUDA profile, run
`start-compact.bat` for the [1536×5120 packed scan](compact-panel.md).
[Test.10 measurements and limits](bulk-panels.md) include a comparison
against the previous executable and independently verified SRBMiner work.
The [wide batch](batch-scan.md) launcher is `start-batch.bat`.
With [early submission](early-submit.md) the two launchers use up to 32
and 8 attempts respectively. [Test.12](compact-checkpoint.md) also
overlaps compact journal writes with GPU work. [Test.21](compact-rollover.md)
moves cleanup of the previous signal into that same interval.
Each profile retains its own
search state in the profile directory. A crash can skip up to 512
reserved attempts. Use Q to save the exact position. When sharing a GPU with
a model, use [Inference First](#inference-first) with single attempts.


The Windows package starts with start.bat. A launch without --config reads
%LOCALAPPDATA%\neuro-miner\miner.local.json. All versions use that private
profile. The release includes the public example, Windows instructions,
licenses and SHA256SUMS.txt. The package installs no service or autostart.

## Pool and display

The CLI keeps the selected host, port and TLS setting through retries.
Windows Schannel uses TLS 1.2 with name, certificate chain and revocation
checks. The socket budget for connect and handshake is 10 seconds, and a
complete write gets 5 seconds. System DNS and trust checks can take longer.
Linux builds with OpenSSL 1.1.1 or later check the trust chain and DNS or IP identity, set DNS SNI and require TLS 1.2 or newer. No CRL or OCSP check is configured on Linux.
A non-TLS build refuses to open a TLS profile. A timeout does not trigger a
plaintext downgrade. Inbound lines are limited to 65535 bytes. A larger
outbound proof can span multiple TLS records.

A Kryptex profile accepts an account plus a separate worker, or one
login/worker field. The latter is split once. Empty sides, multiple slashes
and conflicting workers are rejected. The account receives exactly one
.worker suffix on the wire and the worker is also sent separately. Other
hosts use the configured identity directly. Credentials stay out of the
release. Never copy a live profile into the public example.

The Windows console uses an alternate screen, recalculates its layout after
resize and updates changed rows. P toggles the compute gate and releases
CUDA working buffers on a standalone pause. Inference First retains them by default. Q and Ctrl+C request shutdown. A
noninteractive run prints periodic plain text. Optional system NVML readings
describe the entire CUDA device, matched by PCI bus. Missing readings are
omitted.

The display uses checked tiles over a rolling interval of about 10 seconds.
For Pearl the CPPminer convention in cp_api.h and cp_pp_mac_rate_from_tiles
counts one INT8 multiply-accumulate per H. Each 8 × 16 × 4096 tile contributes
524288 operations. A completed 1024 × 1024 CUDA grid contributes 8192 tiles.
Cancelled work is excluded. On CUDA a submit reports the measured process
average in H/s after a second, otherwise hs is zero. Pool credit is counted
only on a matching accepted response. The speed estimate alone establishes
no pool credit.

Kryptex pdiff is computed for display as 2^224 / (target + 1) using the
unscaled big-endian target. Mean seconds per share are approximately
pdiff × 2^32 / (H/s). Each incoming job supplies the actual bound for the
proof. A mean time is a statistical estimate, with no countdown or guarantee.

## Recovery

One compute thread and one network thread share a bounded queue. At the end
of a series the compute thread waits for queued finds to be committed before
retiring the seed. It can start the next series while responses are pending.
The intent is durable before the first send byte and the terminal response
is durable before the accepted count advances. A disconnect invalidates work.
The first job and each response have separate timeouts. A missing ACK stays
uncertain and is never resubmitted. Shutdown briefly drains late responses.

MinerLedger is separate from the replay SearchJournal. Each hostname needs
its own journal. Relative paths resolve beside the private config. The CUDA
CLI durably reserves the rest of a sequential 64-attempt series before
computing. Misses within this covered prefix need no extra write. Finds,
intents, responses and disconnects save exact state. After an abrupt stop,
recovery can skip up to 63 unstarted slots to preserve single use.

To limit checkpoint growth, inactive progress moves to hashed pages under
the sibling .cold directory. The active checkpoint selects the committed
page slot. The next update writes the inactive slot first. A missing or
corrupt selected page stops the miner. Back up the journal and .cold together
only with the writer closed. Version 0.2 reads 0.1 journals. After a spill,
0.1 cannot read that new checkpoint. Preserve separate older profiles and
journals for rollback. Never truncate a journal to repeat work.

## Validation

Build with proof support and run CTest, tools/replay_pool.py and
tools/replay_recovery.py. The independent 1024 × 1024 check is
tools/test_miner_loopback.py --miner PATH --reference PATH --backend cpu.
For a bounded owner-GPU test use --backend cuda --device 0 under the
exclusive GPU lease. To check a Windows capture on Linux, replace
--reference with --capture-dir DIR, transfer share1.b64 and share2.b64
from that directory, then run with --verify-dir DIR --reference PATH.
The fixture uses a temporary loopback identity, synthetic target, gzip v2
and two distinct proofs from the same job. A capture requires verification
with the separately pinned pearl-proof-check executable. Neither a capture
nor a loopback ACK establishes acceptance by a live pool.

## Inference First

On Windows start the controller from a second terminal in the release directory.
The personal profile directory must already exist. Use the actual metrics port
and engine for this computer. The controller needs Python 3.11+ with its
standard library. Run only one launcher at a time.

```bat
python -I -B tools\inference_control.py --engine vllm --url http://127.0.0.1:8000/metrics --state "%LOCALAPPDATA%\neuro-miner\gpu.state"
start-inference.bat
```

The second command runs in the other terminal. With a 1024² CUDA
profile, test.20 also offers `start-inference-compact.bat` for a single
1536×5120 attempt at a time. This uses the same .compact1536 journal
as the dedicated launcher. Close the previous worker first. An abrupt
exit may skip up to 64 reserved attempts in controlled mode and up to
512 in standalone batch mode. Clean exit persists the exact
position. Use the original launcher to return to shorter attempts.
The larger panel can increase the delay to drain a call in progress.
See [controller replay](controlled-compact.md) for the scope of testing.

The miner reads a local state file and never needs the inference API key. For protected metrics use
`--token-env NAME` in the controller environment only. Without explicit
`--allow-remote`, scraping is limited to loopback. Off-host bearer authentication
requires HTTPS, an IP literal and a matching certificate. Redirects are rejected.
Do not place secrets in URLs. Use SGLang mode with `--engine sglang`.

For multiple cards start one process per unique GPU with
`python -I -B tools/neuro_fleet.py --miner ./neuro-miner.exe --config PROFILE --devices 0,1,2,3 --state STATE`.
One shared STATE makes a tensor-parallel group obey the same decision. Use
`gpu{device}.state` for independent models and one controller per device.
Each process uses its own journal ending in .gpuN. Ctrl+C requests shutdown of
the group. A failing child stops the others. In standalone mode replace the
state option and its argument with `--standalone`.

Starting with test.9 the fleet launcher also accepts explicit panel
options. With a 1024² profile use `--standalone --compact --batch` or
`--standalone --wide --batch` on dedicated cards. For example, on
devices 0 and 1 run the following command.

```bat
python -I -B tools\neuro_fleet.py --miner neuro-miner.exe --config "%LOCALAPPDATA%\neuro-miner\miner.local.json" --devices 0,1 --standalone --compact --batch
```

The compact journals end in `.compact1536.gpu0` and `.compact1536.gpu1`.
The wide mode uses `.wide8192.gpuN`. Explicit 1024×8192 or 1536×5120
profiles need only `--standalone --batch` and add just `.gpuN`. With
a controller, use the default profile, `--compact` or `--wide`. Each attempt
passes an individual admission check. The launcher rejects `--batch` with a
state file or context release before starting workers. The original
profile and defaults stay unchanged. See [the four-GPU measurements](fleet-window.md)
for the scope of the physical tests and limitations.

### Latency and memory

* The default observes running and waiting requests, token counters and cache
  pressure. A busy decoder with no measured latency allowance keeps priority.
  With calibrated vLLM metrics, set `--itl-ms` to an acceptable interval mean
  in milliseconds. Use `--ttft-ms` for a first-token guard. Measure both under
  representative load with mining off first. Available headroom increases
  mining gradually. Approaching the allowance halves the requested duty.
  A violation stops work and backs off future probes. SGLang snapshots do
  not infer ITL from throughput or SSE chunk spacing.
* A fresh idle period (at least three samples over 350 ms) restores full duty.
  A queue, prefill, arrival or KV pressure blocks new work. KV pressure starts
  at 95% and clears below 87%. Missing or invalid metrics pause the miner.
  State readers expire an unchanged grant within 350 ms. The nominal reader
  interval is 3 ms and the default scrape period is 80 ms. Engine reporting
  delays and a synchronous GPU attempt can add more latency.
* [Test.13](dynamic-duty.md) measures the synchronous arithmetic call and
  adjusts the remaining wait when a partial grant changes. The worker
  charges long calls in full. CPU setup and journal writes are excluded.
* Mining duty limits wall time between short attempts. It cannot reserve SMs or
  preempt a running kernel. A manual pause remains in effect across changes
  of the controller state. On an automatic pause the pool connection, journal,
  CUDA buffers and context remain alive. The same applies to P in this mode.
* Only `--release-context` enables cold release. A pressure signal, a long hold
  (over three seconds) or stale state then drops this worker's CUDA allocations
  and context. This uses the [CUDA runtime's process-local device reset](https://docs.nvidia.com/cuda/cuda-runtime-api/cuda_runtime_api/group__CUDART__DEVICE.html).
  Use it only in the dedicated executable with exclusive ownership of the
  process's CUDA context. Reinitialization costs time. Do not select this mode
  on the basis of an idle memory reading alone.
* State files belong on a private local filesystem. One Writer holds a lock,
  replaces the frame atomically and requests a pause on exit. Frame syntax
  is `NIF1 epoch_ms sequence duty_permille reclaim_hint` plus LF. The hint
  only takes effect when the miner opted into cold release. A local integration
  can send a zero grant when receiving a request before dispatch. It must own
  the writer, keep publishing fresh frames and account for all queued work.

See [measurements and limitations](inference-first.md).
