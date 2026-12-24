# SPDX-License-Identifier: MIT
"""Observe stdout arrival gaps on the operator's detached, synthetic fixture.

Keep the command, complete output and exact match of PHASE272. Report a gap
only for a read ending immediately before a quoted cgroup path. No inference
of syscall time, no partial-output authorization, no raw data in the result.
"""
import os
import re
import selectors
import subprocess
from time import perf_counter_ns as clock

TAG = "neuroprobe269"
PLAIN = ("/usr/sbin/nft", "list", "table", "ip", TAG)
BINDING = re.compile(rb'socket cgroupv2 level [0-9]+ (")')
LIMIT = 65536


def gaps(raw, arrivals):
    """arrivals are cumulative (bytes, relative ns) at each nonempty read."""
    offsets = {m.start(1) for m in BINDING.finditer(raw)}
    if len(offsets) != 10:
        raise ValueError("unexpected fixture")
    observed = []
    other = []
    end = last = 0
    for pos, stamp in arrivals:
        if (type(pos) is not int or type(stamp) is not int or
                not end < pos <= len(raw) or stamp < last):
            raise ValueError("invalid arrival")
        if end:
            (observed if end in offsets else other).append(stamp - last)
        end, last = pos, stamp
    if end != len(raw):
        raise ValueError("incomplete arrival record")
    return dict(observed_ns=observed, unresolved=len(offsets)-len(observed),
                reads=len(arrivals), other_ns=sum(other), other_max_ns=max(other, default=None))


def _sample(source, match, minimum):
    raw = bytearray()
    arrivals = []
    with selectors.DefaultSelector() as selector:
        start = clock()
        with subprocess.Popen(PLAIN, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, bufsize=0) as child:
            try:
                selector.register(child.stdout, selectors.EVENT_READ)
                deadline = start + 3_000_000_000
                while True:
                    left = deadline - clock()
                    if left <= 0 or not selector.select(left / 1e9):
                        raise TimeoutError("read deadline")
                    chunk = os.read(child.stdout.fileno(), LIMIT + 1 - len(raw))
                    stamp = clock()
                    if not chunk:
                        break
                    raw.extend(chunk)
                    if len(raw) > LIMIT:
                        raise ValueError("oversized listing")
                    arrivals.append((len(raw), stamp-start))
                status = child.wait()  # operator also bounds the whole process group
                end = clock()
                if status or not arrivals or end >= deadline:
                    raise RuntimeError("incomplete command")
            except BaseException:
                child.kill()
                child.wait()
                raise
    before = clock()
    try:
        ok = match(source, raw.decode().strip(), min_remaining_ms=minimum,
                   version="1.0.9") is True
    except ValueError:
        ok = False
    row = dict(listed_ns=end-start, match_ns=clock()-before, matched=ok)
    if ok:
        row.update(first_data_ns=arrivals[0][1], last_data_ns=arrivals[-1][1],
                   **gaps(raw, arrivals))
    return row


def measure(source, match, *, original_netns, min_remaining_ms):
    if (type(min_remaining_ms) is not int or min_remaining_ms <= 0
            or not isinstance(original_netns, str) or not original_netns.startswith("net:[")
            or os.readlink("/proc/self/ns/net") == original_netns
            or not source.startswith(f"create table ip {TAG}\n")
            or source.count("socket cgroupv2 level ") != 10):
        raise ValueError("need a detached synthetic fixture")
    rows = []
    for _ in range(6):
        row = _sample(source, match, min_remaining_ms)
        rows.append(row)
        if not row["matched"]:
            break
    return dict(rows=rows, reason="complete" if rows[-1]["matched"] else "mismatch")
