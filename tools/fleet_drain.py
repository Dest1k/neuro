"""Reconstruct revocation and first completed work from local, per-PID stdout.

Strictly offline. The native instrumented path has a single synchronous issuer.
The previous completion on NRESUME1 must still match the drained worker.
"""
from pathlib import Path


def _check(predicate):
    if not predicate:
        raise ValueError("inconsistent compute evidence")


def _ns(x):
    return type(x) is int and 0 <= x < 2**63


def _read_output(path):
    _check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 16 * 1024**2)
    return path.read_bytes()


def _records(path, commands, *, shutdown_ns=None):
    events, _ = _record_bytes(_read_output(path), commands, shutdown_ns=shutdown_ns)
    return events


def _record_bytes(output, commands, *, shutdown_ns=None, generation=None):
    """Replay one immutable read. The caller chooses the expected wire version."""
    _check(commands)
    if generation is not None:
        _check(type(generation) is str and len(generation) == 32
               and all(c in "0123456789abcdef" for c in generation))
    snapshots = {}
    last_tiles = 0
    initial_seq = min(commands) - 1
    initial_hold = False
    held_work = None
    last_admit = 0
    result = {}
    last_seq = last_clock = last_done = 0
    closed = False
    for line in output.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            _check(not (b"NPIPE" in line or b"NDRAIN" in line or b"NRESUME" in line))
            continue
        if b"NPIPE" in line:
            fields = line.split()
            _check(not closed and len(fields) == 3 and fields[:2] == [b"NPIPE1", b"CLOSED"]
                   and fields[2].isdigit() and len(fields[2]) <= 19 and _ns(int(fields[2]))
                   and _ns(shutdown_ns) and max(last_clock, shutdown_ns) <= int(fields[2]))
            closed = True
            continue
        if not (b"NDRAIN" in line or b"NRESUME" in line):
            continue
        _check(not closed)
        tag, *fields = line.split()
        drain = tag == (b"NDRAIN1" if generation is None else b"NDRAIN2")
        if drain and generation is not None:
            _check(len(fields) == 8 and fields[-1] == generation.encode("ascii"))
            raw_tiles = fields[-2]
            _check(raw_tiles.isdigit() and len(raw_tiles) <= 19)
            tiles = int(raw_tiles)
            _check(_ns(tiles) and tiles >= last_tiles and (held_work is None or tiles == last_tiles))
            fields = fields[:-2]
        _check((drain or tag == b"NRESUME1") and len(fields) == (6 if drain else 4)
               and all(v.isdigit() and len(v) <= 19 for v in fields))
        seq, *times = map(int, fields)
        _check(_ns(seq) and seq > last_seq and all(_ns(t) for t in times))
        last_seq = seq
        if drain and generation is not None:
            _check(times[3] != 0 or tiles == 0)
            snapshots[seq] = last_tiles = tiles
        # The optional pre-spawn trim is outside the request frames. Its ACK
        # bounds subsequent observations, even if a command was already sent.
        if seq == initial_seq:
            _check(drain and times[1:4] == [0, 0, 0])
            seen, _, _, _, ack = times
            _check(seen <= ack)
            last_clock = ack
            initial_hold = True
            continue
        _check(seq in commands)
        start, _, duty = commands[seq]
        _check(drain == (duty == 0))
        # A new request does not reset the synchronous worker. Even a
        # self-consistent stop/resume pair cannot erase an earlier completion.
        if drain:
            seen, admit, submit, done, ack = times
            # A grant alone cannot establish work before the first NRESUME1.
            if initial_hold:
                _check(done == 0)
            _check(max(start, last_clock) <= seen <= ack and done >= last_done
                   and (admit == submit == done == 0 or 0 < admit <= submit <= done <= seen))
            if held_work is not None:
                # Another zero without a resume cannot change any work time.
                _check((admit, submit, done) == held_work)
            elif done == last_done:
                # NRESUME1 gives admission and completion, but not submission.
                # A later attempt in the same tick has all three times equal.
                _check(admit in (last_admit, done))
            else:
                _check(admit >= last_done)
            held_work = (admit, submit, done)
            last_clock = ack
        else:
            done, admit, prev = times
            if initial_hold:
                _check(prev == 0)
                initial_hold = False
            if held_work is not None:
                _check(prev == last_done)
            _check(max(start, last_clock, prev) <= admit <= done and done > prev >= last_done)
            held_work = None
            last_admit = admit
            last_clock = done
        last_done = done
        result[seq] = times
    return result, snapshots


def _commands(frames, index, key):
    commands = {}
    last_seq, last_time = None, 0
    for row in frames:
        seq = row["sequences"][key]
        start, end = row["start_ns"], row["end_ns"]
        duty = row["duty"][index]
        _check(_ns(seq) and seq > 0 and (last_seq is None or seq == last_seq + 1)
               and _ns(start) and _ns(end) and last_time <= start <= end
               and _ns(duty) and duty <= 1000)
        commands[seq] = (start, end, duty)
        last_time, last_seq = end, seq
    _check(commands)
    return commands


def read_drains(root, data, *, holds=None):
    """Replay exact request frames. Optionally collect per-worker [ACK, grant) spans."""
    devices, frames = data["devices"], data["frames"]
    calls = [c["batch"] for c in data["calls"] if c["controlled"]]
    drains = [dict(d, workers=[]) for d in data["drains"]]
    indices = [i for i, f in enumerate(frames) if f["reason"] == "request"]
    _check(data["drain_events"] is True and type(data["decode"]) is bool
           and len(calls) == len(drains) == len(indices) > 0)
    for i, device in enumerate(devices):
        _check(_ns(device))
        key = str(device)
        worker = data["workers"][key]
        _check(worker["exit"] == 0 and worker["error"] is None
               and _ns(worker["pid"]) and worker["pid"] > 0)
        commands = _commands(frames, i, key)
        directory = Path(root) / key
        _check(not directory.is_symlink())
        shutdown_ns = None
        if data.get("pipe") is True:
            shutdown_ns = data["pipe_shutdown_ns"]
            _check(_ns(shutdown_ns) and shutdown_ns >= frames[-1]["end_ns"]
                   and min(commands) == 2 and "pipe_error" not in data and "pipe_close_error" not in data)
        records = _records(directory / "output", commands, shutdown_ns=shutdown_ns)
        if holds is not None:
            holds[key] = []
        for j, (index, batch, evt) in enumerate(zip(indices, calls, drains)):
            frame = frames[index]
            stop = indices[j + 1] if j + 1 < len(indices) else len(frames)
            seq = frame["sequences"][key]
            end = evt["request_end_ns"]
            _check(frame["sequences"] == evt["sequences"] and not any(frame["duty"])
                   and all(x["request_in_ns"] == evt["request_in_ns"] and x["epoch"] == evt["epoch"]
                           for x in batch)
                   and evt["request_in_ns"] <= evt["publish_start_ns"] <= frame["start_ns"]
                   <= frame["end_ns"] <= evt["inhibit_published_ns"] <= min(x["start_ns"] for x in batch)
                   and max(x["done_ns"] for x in batch) <= end)
            seen, admit, submit, done, ack = records[seq]
            permitted = max(x["first_ns"] for x in batch) if data["decode"] else end
            following = frames[index + 1:stop]
            grants = [f for f in following if f["duty"][i]]
            _check(grants and max(ack, permitted) <= grants[0]["start_ns"])
            # A renewal need not generate NRESUME1. Check every publication
            # through request end, including the tail after the last payload.
            for grant in grants:
                if grant["start_ns"] < end:
                    _check(data["decode"] and grant["reason"] == "decode" and grant["duty"][i] < 1000)
                else:
                    # RequestGate.end resets the idle history for the whole group.
                    _check(grant["start_ns"] >= end + 350_000_000 and grant["duty"][i] == 1000
                           and grant["reason"] in ("idle", "final"))
            # Every fresh zero closes admission, including a second pause
            # after decode. Carry the exact previous completion across each
            # boundary and reject a missing acknowledgement on a transition.
            resumes = []
            frozen = [admit, submit, done]
            closing = False
            last_ack, last_resume = ack, 0
            held_since = ack
            for f in following:
                sample = records.get(f["sequences"][key])
                if not f["duty"][i]:
                    # A positive publication ended the prior hold even if
                    # the worker did not finish an attempt during that grant.
                    if held_since is None:
                        closing = True
                    if sample is not None:
                        if frozen is None:
                            _check(sample[3] >= last_resume)
                            frozen = sample[1:4]
                        _check(sample[1:4] == frozen)
                        last_ack = sample[-1]
                        if held_since is None:
                            held_since = last_ack
                        closing = False
                    continue
                _check(not closing)
                if held_since is not None:
                    # Zero renewals do not break a plateau. The next positive
                    # publication ends it even if no attempt was completed.
                    _check(last_ack <= f["start_ns"])
                    if holds is not None:
                        holds[key].append((held_since, f["start_ns"]))
                    held_since = None
                if sample is None:
                    continue
                completion, first_admit, prev = sample
                _check(frozen is not None and prev == frozen[2]
                       and last_ack <= f["start_ns"] <= first_admit <= completion)
                resumes.append((f, completion, first_admit, prev))
                frozen = None
                last_resume = completion
            _check(resumes and not closing)
            grant, completion, first_admit, _ = resumes[0]
            idle = [r for r in resumes if r[0]["start_ns"] >= end and r[0]["duty"][i] == 1000
                    and r[0]["reason"] == "idle"]
            _check(idle and (j + 1 == len(indices) or idle[0][1] <= drains[j + 1]["request_in_ns"]))
            evt["workers"].append(dict(
                device=device, pid=worker["pid"], epoch=evt["epoch"], sequence=seq,
                hold_seen_ns=seen, last_admitted_ns=admit, last_submit_ns=submit,
                last_done_ns=done, drained_ack_ns=ack, resume_grant_ns=grant["start_ns"],
                resume_publish_end_ns=grant["end_ns"], resume_first_admitted_ns=first_admit,
                resume_first_done_ns=completion, idle_first_done_ns=idle[0][1],
                admissions_after_hold=int(resumes[0][2] < ack),
                activity_after_drain=int(resumes[0][-1] != done), cuda_errors=worker["exit"]))
    return drains
