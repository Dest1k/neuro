# SPDX-License-Identifier: MIT
"""Time one fresh read at a time in the operator's detached network namespace.

The caller supplies the synthetic table and the pinned readback.match. No
table creation, raw output, persistent state or permission decisions here.
"""
import os
import selectors
import subprocess
import time

TAG = "neuroprobe269"
NFT = "/usr/sbin/nft"
ARGS = {
    "version": (NFT, "--version"),
    "plain": (NFT, "list", "table", "ip", TAG),
    "numeric": (NFT, "-n", "list", "table", "ip", TAG),
}


def _sample(mode, source, match, minimum):
    argv = ARGS[mode]
    clock = time.perf_counter_ns
    with selectors.DefaultSelector() as selector:
        start = clock()
        with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as child:
            launched = clock()
            try:
                selector.register(child.stdout, selectors.EVENT_READ)
                if not selector.select(3):
                    raise TimeoutError("no response")
                readable = clock()
                raw, _ = child.communicate(timeout=3)
                finished = clock()
            except BaseException:
                child.kill()
                child.wait()
                raise
            if child.returncode or not raw or len(raw) > 65536:
                raise RuntimeError("unexpected response")
    row = dict(mode=mode, launch_ns=launched-start, readable_ns=readable-start,
               listed_ns=finished-start)
    if mode != "version":
        before = clock()
        try:
            valid = match(source, raw.decode().strip(), min_remaining_ms=minimum,
                          version="1.0.9") is True
        except ValueError:
            valid = False
        row.update(match_ns=clock()-before, matched=valid)
    return row


def measure(source, match, *, original_netns, min_remaining_ms):
    """Call only from an already isolated fixture, never from the service namespace."""
    if (type(min_remaining_ms) is not int or min_remaining_ms <= 0
            or not isinstance(original_netns, str) or not original_netns.startswith("net:[")
            or os.readlink("/proc/self/ns/net") == original_netns
            or not source.startswith(f"create table ip {TAG}\n")):
        raise ValueError("need a detached synthetic fixture")
    rows = [_sample("version", source, match, min_remaining_ms)]
    for mode in ("plain", "numeric", "numeric", "plain") * 3:
        row = _sample(mode, source, match, min_remaining_ms)
        rows.append(row)
        if mode == "plain" and not row["matched"]:
            break
    return rows
