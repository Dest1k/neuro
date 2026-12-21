"""Offline MAINTREAD1. Inject observations by slot, never query a host or grant a lease."""

import datetime as dt
import math
import os
import re
import stat

_UNITS = {
    "apt-daily.timer",
    "apt-daily-upgrade.timer",
    "apt-daily.service",
    "apt-daily-upgrade.service",
}
_MSK = dt.timezone(dt.timedelta(hours=3))
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_ROW = re.compile(
    rb"[1-9][0-9]*: +(?:-> +)?(POSIX|FLOCK|OFDLCK) +ADVISORY +(?:READ|WRITE) +"
    rb"(-1|[1-9][0-9]*) +([a-fA-F0-9]+):([a-fA-F0-9]+):([0-9]+) +"
    rb"([0-9]+) +(EOF|[0-9]+)"
)


def _require(ok):
    if not ok:
        raise RuntimeError("inconclusive or conflicting maintenance observation")


def _stamp(value):
    # The producer uses the C locale. Do not rely on the reader's locale or
    # strptime's permissive weekday and single-digit field handling.
    _require(
        re.fullmatch(
            r"[A-Za-z]{3} [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} MSK",
            value,
        )
    )
    when = dt.datetime.fromisoformat(value[4:-4]).replace(tzinfo=_MSK)
    _require(value[:3] == _WEEKDAYS[when.weekday()])
    return int(when.timestamp())


def _schedules(raw, end):
    _require(type(end) in (float, int) and math.isfinite(end))
    _require(raw.rstrip("\n") == raw.strip())
    _require(re.fullmatch(r"[ -~\n]+", raw))
    times = {}
    seen = set()
    for block in raw.rstrip("\n").split("\n\n"):
        fields = {}
        for line in block.split("\n"):
            key, sep, value = line.partition("=")
            _require(sep and key.isalpha() and key not in fields)
            fields[key] = value
        name = fields["Id"]
        _require(name in _UNITS and name not in seen)
        seen.add(name)
        _require(fields["Result"] == "success" and fields["Job"] == "")
        state = (fields["ActiveState"], fields["SubState"])
        # Legacy snapshots omit LoadState. A mask alone cannot stop a unit.
        load = fields.get("LoadState", "loaded")
        _require(load in ("loaded", "masked"))
        if name.endswith(".service"):
            _require(state == ("inactive", "dead"))
            continue
        # POLICY2 disables only the installer. Keep checking the schedule of
        # a still-running timer even if its boot-time activation was disabled.
        stopped_installer = (
            name == "apt-daily-upgrade.timer"
            and state == ("inactive", "dead")
            and fields.get("LoadState") == "loaded"
            and fields.get("UnitFileState") == "disabled"
            and fields.get("Persistent") == "no"
        )
        if load == "masked" or stopped_installer:
            _require(state == ("inactive", "dead"))
            last = fields.get("LastTriggerUSec") or None
            if last is not None:
                _stamp(last)
            times[name] = None, last
            continue
        _require(state == ("active", "waiting"))
        next_time = _stamp(fields["NextElapseUSecRealtime"])
        last = fields["LastTriggerUSec"]
        _require(_stamp(last) < next_time and next_time > end)
        times[name] = next_time, last
    _require(seen == _UNITS)
    return times


def _identity(node):
    mode, dev, ino = node.st_mode, node.st_dev, node.st_ino
    _require(all(type(v) is int for v in (mode, dev, ino)))
    _require(0 <= mode <= 0o177777 and stat.S_ISREG(mode))
    _require(0 <= dev < 2**64 and 0 < ino < 2**64)
    key = os.major(dev), os.minor(dev), ino
    _require(os.makedev(*key[:2]) == dev)
    return key


def _row_key(line):
    match = _ROW.fullmatch(line)
    _require(match is not None)
    kind, pid, major, minor, inode, start, stop = match.groups()
    _require((kind == b"OFDLCK") == (pid == b"-1"))
    if kind == b"FLOCK":
        _require(start == b"0" and stop == b"EOF")
    _require(int(start) < 2**64 and (stop == b"EOF" or int(start) <= int(stop) < 2**64))
    key = int(major, 16), int(minor, 16), int(inode)
    _require(key[0] < 2**32 and key[1] < 2**32 and 0 < key[2] < 2**64)
    return key


def _complete(frame, kind):
    _require(type(frame) is tuple and len(frame) == 2)
    data, complete = frame
    _require(complete is True and type(data) is kind)
    return data


def check(end, source, first, notify=None):
    """Observe once. Use a fresh dict per call and never serialize the exception.

    snapshot() and table() return (text, complete) and (bytes, EOF). stat()
    receives a slot in 1..6. A None next time denotes a stopped timer
    under the observed policy. This snapshot cannot prove window isolation.
    """
    _require(type(first) is dict and not first)
    stage, number, line_no = "schedule.read", None, None
    try:
        raw = _complete(source.snapshot(), str)
        _require(raw.endswith("\n"))
        stage = "schedule.parse"
        times = _schedules(raw, end)

        owners = {}
        for number in range(1, 7):
            stage = "stat.before"
            node = source.stat(number, follow_symlinks=False)
            stage = "identity.before"
            key = _identity(node)
            stage = "identity.alias"
            _require(key not in owners)
            owners[key] = number

        stage, number = "table.read", None
        data = _complete(source.table(), bytes)
        stage = "table.parse"
        for line_no, line in enumerate(data.splitlines(keepends=True), 1):
            _require(line.endswith(b"\n"))
            key = _row_key(line[:-1])
            if key in owners:
                stage, number = "table.busy", owners[key]
                _require(False)

        line_no = None
        for number in range(1, 7):
            stage = "stat.after"
            node = source.stat(number, follow_symlinks=False)
            stage = "identity.after"
            key = _identity(node)
            stage = "identity.changed"
            _require(owners.get(key) == number)

        stage, number = "reboot", None
        _require(source.reboot_required() is False)
        return times
    except BaseException as exc:
        # Keep the original instance even when the errno property itself fails.
        first.update(error=exc, stage=stage, number=number, line=line_no, errno=None)
        try:
            code = getattr(exc, "errno", None)
            if type(code) is int:
                first["errno"] = code
            if notify is not None:
                notify(stage, number, line_no, first["errno"])
        except BaseException:  # noqa: BLE001 - always re-raise the primary failure below
            first["diagnostic_failed"] = True
        raise
