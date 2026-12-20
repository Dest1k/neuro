"""Finite passive checks for a future accepted open-access pair.

Caller excludes manual maintenance through the end of recovery. No dispatch
on import, no cached observation, no retries. The live guard still needs to
pin the telemetry reader and check guest maintenance, workload and ingress.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time


LINK = "76dd0e235750f071edf90e5a1ec51937ddb54319f1fc572b33e7b451c64e1272"
MONITOR = "4d89a53edbdbd50e0d7157b43ab8009a6d8d09544f88f8bc6856092b3826bf0e"
HORIZON = "930414553e4ce1b300d414591a5f5891ce63b3abf524c1f1fc9d7ffcb9891ad9"
SCHEDULE = "196a22ecc1e905d642b4791fa4e6e38d42a6258a9997cc63f63cbf27d2f84263"


def _require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def _pinned(path, pin):
    _require(path.resolve(strict=True) == path and path.is_file(), "input path")
    data = path.read_bytes()
    _require(hashlib.sha256(data).hexdigest() == pin, "input changed")
    return data


def _save(folder, name, value):
    body = json.dumps(value, sort_keys=True, allow_nan=False).encode()
    fd = os.open(folder / (name + ".json"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
    base = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(base)
    finally:
        os.close(base)


def _metrics(row, boot):
    _require(row["boot"] == boot and row["trusted"] is True and row["stable"] is True,
             "unbound metrics source")
    (first, key), (last, other) = row["events"]
    _require(type(key) is list and len(key) == 3 and key == other
             and all(type(v) is int and v > 0 for k in (key, other) for v in k),
             "ambiguous telemetry identity")
    _require(type(first) is type(last) is int and row["begin"][1] <= first < last <= row["end"][1]
             and 9_000_000_000 < last - first < 11_000_000_000, "telemetry cadence")
    return key


def _maintenance(host, node):
    _require(all(host[k] is True for k in ("same", "qmp_running", "query"))
             and all(host[k] is False for k in ("freeze", "hook", "lock", "migrating", "vmstate"))
             and host["hostpci"] == host["slots_matched"] == 4
             and host["migration_unsupported"] == host["vfio"] == host["blocked"] == 8,
             "VM assignment or state changed")
    _require(all(host[k] == 0 for k in ("possibly_applies", "scheduled", "active_log", "ha",
                                         "replication", "cron_matches"))
             and host["active_maintenance"] in (None, 0)
             and node["conflicts"] == node["target_tasks"] == 0 and type(node["node_tasks"]) is int,
             "maintenance overlap or incomplete node view")
    # Cluster-wide active task summaries may be unavailable on this install.
    # Require the local task list and disambiguate the dpkg database timer.
    clear = host["timers_hint"] == node["timer_count"] == 0
    package = (host["timers_hint"] == node["timer_count"] == 1
               and node["is_dpkg_only"] is True and node["dpkg_action"] is True
               and node["vm_action"] is False)
    _require(clear or package, "unresolved maintenance timer")


def preflight(root: Path, folder: Path, boot: str, guard: callable) -> list[int]:
    guard()
    s = folder.lstat()
    _require(folder.resolve(strict=True) == folder and stat.S_ISDIR(s.st_mode)
             and s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == 0o700, "private folder")
    _require(re.fullmatch("[0-9a-f]{64}", boot), "boot pin")
    service = root / "authority64/local13/return5"
    link = _pinned(root / "siterestore2-owner/link.py", LINK)
    monitor = _pinned(root / "livect10/read-monitor.py", MONITOR)
    horizon = _pinned(service / "horizon.py", HORIZON)
    schedule = _pinned(service / "schedule-detail.py", SCHEDULE)
    scope = {}
    exec(compile(link, "verified-link", "exec"), scope)
    ssh = scope["SSH"]
    _require(ssh[0] == "ssh" and all(k in ssh for k in
             ("BatchMode=yes", "StrictHostKeyChecking=yes", "UpdateHostKeys=no")), "transport")
    vm = re.search(rb"run\('qm','status','([0-9]+)','--verbose'\)", horizon)[1].decode()

    def observe(label, data, guest=False):
        guard()
        before = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        name = "preflight-" + label
        _save(folder, name + ".intent", dict(start=before, sha256=hashlib.sha256(data).hexdigest()))
        command = "/usr/bin/python3 -IB -"
        if guest:
            command = f"qm guest exec {vm} --timeout 22 --pass-stdin 1 -- " + command
        result = subprocess.run([*ssh, command], input=data, capture_output=True, timeout=30)
        _require(result.returncode == 0 and not result.stderr, "preflight transport")
        obj = json.loads(result.stdout)
        if guest:
            _require(obj["exited"] == 1 and obj["exitcode"] == 0
                     and not any(obj.get(k) for k in ("out-truncated", "err-truncated", "err-data")),
                     "guest observation")
            obj = json.loads(obj["out-data"])
        after = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        _save(folder, name, dict(start=before, end=after, data=obj))
        guard()
        _require(0 < after - before < 30_000_000_000, "stale preflight")
        return obj

    source = _metrics(observe("monitor", monitor, guest=True), boot)
    _maintenance(observe("horizon", horizon), observe("schedule", schedule))
    guard()
    return source
