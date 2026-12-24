# SPDX-License-Identifier: MIT
"""Paired CPU-only formatter experiment. No production authorization path."""
from contextlib import ExitStack
import os
from pathlib import Path
import re
import runpy
import subprocess
from time import perf_counter_ns as clock

align_ids = runpy.run_path(str(Path(__file__).with_name("idmap_cost.py")))["align_ids"]
NAME = re.compile(r'socket cgroupv2 level (2) "([a-z0-9.-]+\.slice/[a-zA-Z0-9._@-]+)"(?= counter )')
NUM = re.compile(r'socket cgroupv2 level ([1-9][0-9]{0,2}) ([1-9][0-9]{0,19})(?= counter )')
ROOT = "/sys/fs/cgroup"
ORDER = ("plain", "ids", "ids", "plain", "ids", "plain", "plain", "ids") * 2


def _expected(source):
    pairs = tuple((int(level), name) for level, name in NAME.findall(source))
    if (len(pairs) != 10 or source.count("socket cgroupv2") != 10
            or any(name.split("/")[1] in (".", "..") for _, name in pairs)):
        raise ValueError("unexpected fixture")
    return pairs


def _snapshot(expected, stack):
    # Hold the actual directories across the read. Resolve each path anew
    # after the read, disallow symlinks, never build a path from reader output.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_PATH | os.O_CLOEXEC

    def opened(part, *, parent=None):
        fd = os.open(part, flags, dir_fd=parent)
        stack.callback(os.close, fd)
        return fd

    root = opened(ROOT)
    device = os.fstat(root).st_dev
    result = {}
    for _, name in expected:
        if name in result:
            continue
        top, leaf = name.split("/")
        parent = opened(top, parent=root)
        record = os.fstat(opened(leaf, parent=parent))
        if record.st_dev != device or os.fstat(parent).st_dev != device:
            raise ValueError("unexpected filesystem")
        result[name] = record.st_ino
    return device, result


def _translate(text, expected, before, after):
    if before[0] != after[0]:
        raise ValueError("device changed")
    actual = tuple((int(level), int(number)) for level, number in NUM.findall(text))
    bound = iter(align_ids(expected, actual, before[1], after[1]))

    def restore(m):
        level, name = next(bound)
        # Preserve the actual level token and all bytes except the decimal ID.
        return m[0][:m.start(2)-m.start()] + '"' + name + '"'

    return NUM.sub(restore, text)


def _sample(source, match, original, minimum, mode, reader):
    start = clock()
    with ExitStack() as stack:
        if mode == "ids":
            expected = _expected(source)
            before = _snapshot(expected, stack)
        prepared = clock()
        child = subprocess.run([reader, mode, original], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3)
        listed = clock()
        if child.returncode or child.stderr or not 0 < len(child.stdout) <= 65536:
            raise RuntimeError("reader failed")
        text = child.stdout.decode("ascii").strip()
        if mode == "ids":
            after = _snapshot(expected, stack)
            text = _translate(text, expected, before, after)
    checked = clock()
    ok = match(source, text, min_remaining_ms=minimum, version="1.0.9") is True
    end = clock()
    return dict(mode=mode, matched=ok, prepare_ns=prepared-start, command_ns=listed-prepared,
                decode_ns=checked-listed, match_ns=end-checked, total_ns=end-start)


def measure(source, match, *, original_netns, min_remaining_ms):
    if (type(min_remaining_ms) is not int or min_remaining_ms <= 0
            or not isinstance(original_netns, str) or not original_netns.startswith("net:[")
            or os.readlink("/proc/self/ns/net") == original_netns
            or not source.startswith("create table ip neuroprobe269\n")):
        raise ValueError("need a detached synthetic fixture")
    _expected(source)
    reader = Path(__file__).resolve().with_name("render276")
    rows = []
    for mode in ORDER:
        try:
            row = _sample(source, match, original_netns, min_remaining_ms, mode, reader)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return dict(reason="read_failed", failed_mode=mode, rows=rows)
        except ValueError:
            return dict(reason="mismatch", failed_mode=mode, rows=rows)
        rows.append(row)
        if row["matched"] is not True:
            return dict(reason="mismatch", failed_mode=mode, rows=rows)
    return dict(reason="complete", rows=rows)
