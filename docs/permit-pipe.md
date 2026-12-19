# Compact control via a private pipe, 2026-12-17

The default file transport remains available. Use a dedicated anonymous
pipe per worker, one RequestGate for the group, Python with nonblocking
pipe support (3.12+ on Windows) and an authorized exclusive GPU lease.
Flags on the worker are `--inference-pipe --progress --drain-events`.
The first command is a zero with trim, sequence 1. A single issuer reads
before each prepared launch. It coalesces positive heartbeats, preserves
queued holds and never extends the original TTL on reread. A fresh grant
can recover a missed heartbeat on the same connection. Closing the pipe,
a gap in sequence or invalid framing requires a new channel. NPIPE1 CLOSED
must invalidate a full-grant trial and any fleet run still measuring.
In the Linux harness use `run_window(..., pipe=True, drain_events=True)`.
Keep decode disabled until a separately authorized idle-only run passes.

The [DRAIN4 replay](gb202-drain4-20261218.md) checks each observed HOLD
against its own worker's write interval. A fresh renewal cannot replace
the required first ACK of a phase. A fresh stamp cannot prove delivery.
Linux loopback can also record [the first complete read of each required
ACK](gb202-drain-observation-20261218.md) during a synthetic request with
`--drain-tiles --observe-drain`. This is a separate timing distribution.

## Ordering on a verified hit

With drain reporting and a synchronous backend, the worker checks the
control channel again immediately after validating a hit and its proof.
It publishes the completed tile count once before acknowledging a queued
hold. The console samples progress under the same lock as the ACK. A
positive grant queued behind the hold stays pending for the next read.
NDRAIN1 confirms that compute has returned. The attempt can still be
waiting for journal I/O or submission. The journal must be updated before
queueing a proof, and a pool response is required to count acceptance.

If emitting a resume or drain event fails at this check, the worker stops
new launches, settles the verified attempt and reports a fatal error after
the normal bounded shutdown. A missing ACK invalidates the run. A hold
arriving during journal I/O can still wait for that I/O to finish. The CPU
tests check ordering and accounting. GPU latency requires separate trials.

When drain events are enabled, waiting for a job, queue space, series
rollover or manual resume uses the next control poll as a deadline.
The 3 ms poll interval limits the requested sleep. Scheduling, host work
and output may still delay an ACK. A scripted CPU test blocks the
transport with a single-slot queue and two verified hits, checks that
the hold is acknowledged while blocked, then requires exactly two sends
and two responses after release.

## Tile snapshots for resident trials

The resident harness accepts `--drain-tiles` with a matching worker build.
It supplies `--drain-tiles ID` to each worker together with
`--inference-pipe --progress --drain-events`. Each ID consists of 32 lowercase
hexadecimal characters. It labels one worker invocation in the report and
its output. Process identity still needs independent verification.

```text
NDRAIN2 seq seen_ns admitted_ns submit_ns done_ns ack_ns tiles ID
```

The first six fields after the tag retain the NDRAIN1 semantics. The single
compute thread reads the same counter as NPROG1 immediately before stamping
the ACK under the progress output lock. Only that thread increments the
counter. Keep that ownership if proof work moves to another thread. An
output lock alone cannot serialize an independent writer of the counter.
There is one flush per ACK. NRESUME1 remains unchanged.

The resident reader requires a matching ID and version throughout the log.
It rejects a change in tiles across renewed holds or between an ACK and
the first held sample. The original NDRAIN1 mode and fleet reader remain
available for existing recordings. They cannot establish the exact tile
count at ACK. No ACK certifies a proof or a pool submission.

## Single-GPU evidence

[Measurements and executable hashes](permit-pipe-windows.json) from one
RTX 5080 Laptop, Windows, driver 617.14. Loopback v3 jobs only. The first
binary predates the clock rollback fix and terminal event. G denotes file,
P pipe. At 1000‰, compact 1536 by 5120, attempts measured after 4 s warmup
in 16 s launches, GPPG then PGGP. Weighted rates were 63.313 and 64.543
TMAC/s (P +1.94%). Approximate full-run energy was 1.479 and 1.399 J/TMAC
by 200 ms NVML board power integration. Power and clock drift between
launches was large. This is diagnostic evidence, insufficient for an
efficiency or parity claim. Retain the opt-in only.

The final binary at 2f23c58 passed 32 ordinary synthetic arrivals. Maximum
acknowledgment was 2.5323 ms. Under an interrupted heartbeat, counters
stayed flat after expiry, then advanced on the same PID 3.7361 ms after a
fresh grant. Closing the writer after another full grant produced a terminal
signal after 0.3831 ms and a flat counter over 18 progress samples.
A separate 32 s timed full-grant run at target 2^210, header suffix 24301
(little endian), produced 31 independently verified solutions inside the
window. The 34 total ACKs include shutdown. Ordinary unmarked misses spent
4.54 µs reading a permit. Unmarked hits averaged 9.19 ms in postcheck.

Two further 32-cycle runs at target 2^214 used the same fleet fixture.
The first used a private driver equivalent to the packaged capture, the
second used the packaged capture. The packaged verifier replayed both.
The 142 + 146 solutions all passed the independent reference, with 288
distinct solution identities including shutdown. No comparison to a pool
or SRBMiner. All 64 arrivals produced matching drain and return records.

| High-hit run | Last callback tail max | ACK p95 | ACK max | First done after grant max |
|---|---:|---:|---:|---:|
| A | 0.450 ms | 8.476 ms | 9.231 ms | 20.108 ms |
| B | 0.533 ms | 9.625 ms | 11.371 ms | 22.807 ms |

At the slowest ACK the callback had returned 10.862 ms before the worker
saw the hold. Inspect host postcheck and proof preparation next. Bound the
time until a hold can be observed while preserving the success check
before acknowledging drain. Do not equate ACK with GPU runtime or a
one-card tail with TP4. A 32-sample nearest-rank p99 is the maximum.

## Reproduction

Use private fresh output directories. Collect with the lease, verify the
original counters, command journal, worker output and proof files offline.
An independent checker is required. No model or external pool is used.

```sh
python -IB tools/bench_panel_rate.py --miner "$EXE" --compact --controlled --seconds 16 --warmup 4 --pipe
python -IB tools/bench_worker_drain.py --miner "$EXE" --device 0 --cycles 32 --output "$D" --pipe
python -IB tools/bench_pipe_proofs.py --miner "$EXE" --root "$A" --device 0 --cycles 32
python -IB tools/bench_pipe_proofs.py --miner "$EXE" --root "$B" --device 0 --cycles 32
python3 -IB tools/bench_pipe_proofs.py --reference "$REF" --root "$A" --root "$B"
```

Omit `--pipe` for the file rate comparison. The controlled worker has
one attempt in flight. Keep the existing standalone release and journals
intact. Revert to the file launch path by removing the pipe option in the
harness before the next start. No service or release has been switched.

## Locating a slow acknowledgement

The same worker binary produced the following counts on the saved laptop
captures. The 5 ms threshold is the initial drain screening bound. Each row
has 32 synthetic arrivals. Only the two high-hit rows use the proof fixture.

| Capture | ACK over 5 ms | Callback already done at request entry among those | Max ACK (ms) |
|---|---:|---:|---:|
| Ordinary, target one | 0 | 0 | 2.5323 |
| High-hit A | 4 | 4 | 9.2310 |
| High-hit B | 3 | 2 | 11.3709 |

For every slow request, the last synchronous callback finished no later
than 0.5086 ms after entry. The delay occurs mostly before the worker
observes the hold. These logs lack individual proof and ledger timestamps,
so they cannot attribute that delay to either operation. A nearby receipt
can belong to an earlier attempt.

For a diagnostic run on an exclusively leased device, add
`--attempt-timing` to the **capture** command for `bench_pipe_proofs.py`.
Use the same reference command for offline replay. Keep a separate
untimed control with matched conditions. Timing adds host checkpoints
and the existing sampled CUDA events. Do not mix the two rates.

The worker records up to 2048 verified hits, including warmup. It emits
the following rows after the worker joins, before the final counters.
All seven values use host steady-clock nanoseconds.

```text
NHIT1 done before_proof after_proof after_verify ledger_begin ledger_end finished
```

* `done` is the exact callback return timestamp used for NDRAIN1. Match
  it by equality within one worker log. A miss or an unrelated completion
  leaves the request unmatched.
* `to_proof` includes the winning tile lookup and materialization.
  `proof` includes the CPU tile check and proof construction. `verify`
  covers the verifier call and adjacent coordinator checks.
* `to_ledger` includes result handling and confirmation. `ledger` times
  the call to finish the attempt in the ledger. `finish` includes queue
  handling and accounting. This does not measure network acceptance.
* `overlap_ns` intersects each stage with the period from the later of
  request entry and callback return to the instant the hold was seen.
  A queue wait can service the hold before the attempt finishes.
  Any remaining gap is unattributed. Overlap alone cannot prove causality.

`hit_timing.summary` groups requests into `all` and `ack_entry_gt_5ms`.
The latter includes only worker ACKs with `NDRAIN1.ack - request_in_ns`
strictly greater than 5,000,000 ns. The controller's end time plays no
part in this comparison. Both groups count exact matches, unmatched
requests and callbacks completed before entry. The last count includes
unmatched requests. Only matches contribute to `window_ns`, the six
`overlap_ns` totals and the remaining `uncovered_ns`. A zero total with
no matches gives no information about the cause of the delay.

A requested trace with missing, malformed, overlapping or excess records
fails the timing check. The independent proof and drain verdicts remain
available. Legacy captures without timing retain their original format.
The Linux CPU test uses a real proof, a scripted peer and a hold during
the callback. It checks matching completion times and exactly one submit.
The CUDA cost of the new timing option remains unmeasured.

## PROOFPIPE1. Сравнение C и W на одной карте

19 декабря 2026 года. Однокарточный инструмент поддерживает NDRAIN2
в обоих режимах. C выполняет все стадии в том же потоке. В W владелец
вычислительного допуска обслуживает управление, пока отдельный поток
строит и проверяет доказательство. Оба режима сохраняют окончательный
ACK. Раннее чтение HOLD и возврат из вычислительного вызова измеряют
другие события.

Эта пара нужна после базового сравнения пакетного и управляемого
исполнения на GPU0. Она проверяет частые находки на локальном задании
v3 с целью 2²¹⁴. Сравнение со штатным пулом и измерения задержек
инференса проводятся отдельно. Для четырёх устройств предусмотрен
[другой запуск](cycle1-resident-loopback.md#proofloop1-сравнение-на-четырёх-устройствах).

### Команды оператора

Использовать один и тот же [экспериментальный Linux-бинарник](gb202-proofcli1-20261219.md)
с CUDA и `NEURO_EXPERIMENTAL_PROOF_WORKER=ON`. Исполнитель получает от
локального приёмника уже готовый профиль 1536 × 5120. Дополнительный
`--compact` для исходного профиля 1024 × 1024 здесь не нужен.

Каждый захват требует подтверждённой передачи GPU0, непрерывного
наблюдения, резерва возврата и отдельного нового каталога. Между
запусками оператор проверяет выход предыдущего процесса и заново
подтверждает допуск. Команды показаны для четырёх синтетических
обращений на режим. Для зеркальной серии поменять порядок и взять
новые каталоги. Частые находки не гарантированы.

```sh
python3 -IB tools/bench_pipe_proofs.py --root "$OUT_C" --miner "$MINER" \
  --device 0 --cycles 4 --drain-tiles
```

```sh
python3 -IB tools/bench_pipe_proofs.py --root "$OUT_W" --miner "$MINER" \
  --device 0 --cycles 4 --drain-tiles --proof-worker
```

После выхода обоих исполнителей проверка сохранённых файлов выполняется
отдельным эталонным верификатором без запуска майнера.

```sh
python3 -IB tools/bench_pipe_proofs.py --reference "$REF" --root "$OUT_C" --root "$OUT_W"
```

### Что подтверждает отчёт

- В каждом запуске новый идентификатор поколения из 32 шестнадцатеричных
  знаков. Команды NIF1 идут через stdin. При захвате и повторном разборе
  каждая запись NDRAIN2 должна совпадать с поколением в `commands.json`.
  Режим без обоих флагов сохраняет NDRAIN1. Для W обязательны
  `--drain-tiles` и отсутствие `--attempt-timing`. Профилирование C
  с `--attempt-timing` проводить отдельно от пары.
- В W значение `proof_worker_requested=true` фиксирует выбор режима.
  Оно не доказывает работу потока. При захвате `proof_ok` остаётся
  неопределённым. При повторном разборе проверяются все переданные
  доказательства, их уникальность, возможные повторы между каталогами
  и соответствие итоговых счётчиков. Принятие внешним пулом не проверяется.
- `ack_tiles` содержит число завершённых тайлов при ACK по порядку
  запросов. В этом сценарии без отмен до первого запроса, между
  запросами и после последнего должны быть завершённые попытки.
  Счётчик кратен 61 440 и не превышает итог. После последнего HOLD
  обязательно подтверждение возобновления работы.
- Метрики `hold_seen_ms`, `work_tail_ms` и `drain_ms` отсчитываются
  от входа запроса. Для уступки сравнивать именно `drain_ms`.
  Первый завершённый вызов после конца запроса даёт `idle_return_ms`.
  Счётчики, подтверждения и диагностические метки разбираются по одним
  и тем же байтам вывода. При неверном поколении или типе поля режима
  `drain_ok=false` сохраняет независимый вердикт о доказательствах.

### Проверка перед передачей

Кими подготовила поддержку флагов и поколения в `29f23f47d`. При интеграции
сохранены ограничение размера вывода 16 МиБ и отказ от символьных ссылок.
Строка `"false"` больше не принимается за выбор W. В исходном синтетическом
примере на HOLD были учтены все 122 880 тайлов двух попыток, хотя после
него заявлен ещё один завершённый вызов. Теперь такой пример отклоняется.
В положительном примере 61 440 тайлов на ACK, 122 880 в конце.

Выполнены 65 локальных проверок. В тесте захвата использованы реальный
канал NIF1, подменённый процесс и управляемые часы. Неверное поколение
привело к отказу без запасного запуска. Две настоящие CPU-сборки CLI
в изолированной сети отклонили W до первого положительного разрешения.
Обычная сборка отклонила флаг, экспериментальная дошла до проверки
доступности CUDA. Обе получили только начальный нулевой кадр. Файлов
доказательств и записей в журнале нет. Доказательства в синтетических
тестах проверял подменённый верификатор. Измерений GPU и выигрыша W
этот результат не устанавливает.

```sh
for suite in bench_pipe_proofs bench_worker_drain final_drain fleet_drain
do
  python3 -IB -m unittest discover -s tests -p "test_${suite}.py" -v || exit 1
done
python3 -BsE tools/neuroctl.py source-check
```
