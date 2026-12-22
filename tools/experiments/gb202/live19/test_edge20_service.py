"""EDGE20. Linux-only, user scope, no miner, network, GPU or installed units.

Run using python3 -IBS test_edge20_service.py /absolute/path/to/tmux
Set TMUX_LIBDIR if the verified binary was extracted locally.
Only this program's temporary unit and its own exec pane are eligible.
"""
import json
import os
from pathlib import Path
import re
import secrets
import select
import shlex
import signal
import subprocess as sp
import sys
import tempfile
import time

CLOCK = time.monotonic_ns
HERE = Path(__file__).resolve()
PY = [sys.executable, "-IBS", str(HERE)]
TERM = signal.SIGTERM


def put(root, key, **values):
    tmp = root / (key + ".tmp")
    tmp.write_text(json.dumps(dict(at=CLOCK(), **values)))
    tmp.replace(root / key)


def get(root, key):
    return json.loads((root / key).read_bytes())


def wait_file(root, key):
    end = CLOCK() + 4_000_000_000
    while not (root / key).exists():
        if CLOCK() > end:
            raise TimeoutError(key)
        time.sleep(.005)
    return get(root, key)


def tm(root, *args, timeout=1.0):
    config = get(root, "config")
    env = dict(PATH="/usr/bin:/bin", HOME=str(root), SHELL="/bin/sh", TERM="xterm",
               LD_LIBRARY_PATH=config["lib"])
    return sp.check_output([config["tool"], "-S", str(root / "tm"), "-f", "/dev/null", *args],
                           env=env, cwd=root, text=True, timeout=timeout).strip()


def stat(pid):
    row = Path("/proc", str(pid), "stat").read_text().rsplit(")", 1)[1].split()
    if row[0] in ("X", "Z"):
        raise ValueError("dead process")
    return [int(row[i]) for i in (1, 2, 3, 4, 5, 19)]


def local_group(root, pid):
    actual = Path("/proc", str(pid), "cgroup").read_text().strip()
    if not actual.startswith("0::/") or not actual.endswith("/" + root.name + ".service"):
        raise ValueError("wrong fixture group")
    return actual


def pane(root):
    pid = os.getpid()
    assert os.getsid(0) == os.getpgrp() == os.tcgetpgrp(0) == pid
    local_group(root, pid)
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    signal.signal(signal.SIGINT, lambda *_: None)
    delay = 2 if get(root, "config")["mode"] == "timeout" else .2

    def term(*_):
        put(root, "enter", foreground=(os.tcgetpgrp(0) == pid))
        time.sleep(delay)
        put(root, "exit", foreground=(os.tcgetpgrp(0) == pid))
        raise SystemExit(0)

    signal.signal(TERM, term)
    put(root, "child", pid=pid, birth=stat(pid)[-1])
    signal.pause()


def launch(root):
    signal.signal(TERM, lambda *_: sys.exit(143))
    cmd = "exec " + shlex.join(PY + ["pane", str(root)])
    tm(root, "new-session", "-d", "-s", "fixture", cmd)
    wait_file(root, "child")
    tm(root, "set-option", "-w", "remain-on-exit", "on")
    tm(root, "pipe-pane", "-t", "fixture:0.0", "exec cat >/dev/null")
    tm(root, "set-hook", "-g", "pane-died", "wait-for -S child-finished")
    facts = identify(root)
    put(root, "ready", identity=facts)
    while True:
        time.sleep(1)


def identify(root):
    identity = tm(root, "display-message", "-p", "-t", "fixture:0.0",
                  "#{pid} #{pane_pid} #{pane_tty} #{pane_dead} #{pane_pipe} #{version}")
    server, number, terminal, dead, pipe, version = identity.split()
    pid = int(number)
    parent, pgid, sid, tty, tpgid, birth = stat(pid)
    child = get(root, "child")
    assert pid == pgid == sid == tpgid == child["pid"] and birth == child["birth"]
    assert tty == os.stat(terminal).st_rdev != 0 and parent == int(server) != pid
    assert (dead, pipe, version) == ("0", "1", "3.4")
    assert local_group(root, pid) == local_group(root, parent) == local_group(root, "self")
    assert Path("/proc", number, "cmdline").read_bytes().split(b"\0")[:-1] == [
        os.fsencode(s) for s in PY + ["pane", str(root)]]
    return [pid, birth, parent, stat(parent)[-1], tty]


def synchronous(root):
    # This is solely an ExecStop of the temporary CPU fixture.
    local_group(root, "self")
    expected = get(root, "ready")["identity"]
    cfg = get(root, "config")
    if cfg["mode"] == "mismatch":
        expected[1] += 1
    end = CLOCK() + 1_000_000_000
    if identify(root) != expected:
        put(root, "refused", reason="identity")
        return 2
    fd = os.pidfd_open(expected[0])
    try:
        assert identify(root) == expected
        exited = select.poll()
        exited.register(fd, select.POLLIN)
        assert not exited.poll(0) and CLOCK() < end
        put(root, "target")
        signal.pidfd_send_signal(fd, TERM)
        remaining = max(0, (end - CLOCK()) // 1_000_000)
        if not exited.poll(remaining):
            put(root, "refused", reason="timeout")
            return 3
        put(root, "departed")
        tm(root, "wait-for", "child-finished", timeout=max(.001, (end - CLOCK()) / 1e9))
        row = tm(root, "display-message", "-p", "-t", "fixture:0.0",
                 "#{pid} #{pane_pid} #{pane_dead} #{pane_dead_status} #{pane_dead_signal}",
                 timeout=max(.001, (end - CLOCK()) / 1e9))
        assert row.split() == [str(expected[2]), str(expected[0]), "1", "0"], row
        assert stat(expected[2])[-1] == expected[3] and CLOCK() < end
        put(root, "witness", status=0)
        return 0
    finally:
        os.close(fd)


def run(tool, mode):
    token = "neuro-edge20-" + secrets.token_hex(8)
    unit = token + ".service"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / token
        root.mkdir(mode=0o700)
        put(root, "config", mode=mode, tool=tool, lib=os.getenv("TMUX_LIBDIR", ""))
        options = ["--property=" + s for s in (
            "Type=simple", "KillMode=control-group", "KillSignal=SIGTERM", "SendSIGHUP=no",
            "SendSIGKILL=yes", "Restart=no", "TimeoutStopSec=8s", "RuntimeMaxSec=15s",
            "SuccessExitStatus=143", "UMask=0077")]
        if mode != "group":
            raw = PY + ["synchronous", str(root)]
            assert all(re.fullmatch(r"[A-Za-z0-9_./-]+", arg) for arg in raw)
            options.append("--property=ExecStop=" + " ".join(raw))
        sp.run(["systemd-run", "--user", "--collect", "--quiet", "--unit=" + unit,
                *options, *PY, "launch", str(root)], timeout=4, check=True)
        try:
            facts = wait_file(root, "ready")["identity"]
            group = local_group(root, facts[0])
            assert group == local_group(root, facts[2])
        finally:
            begin = CLOCK()
            stopped = sp.run(["systemctl", "--user", "stop", unit], capture_output=True, timeout=10)
        elapsed = (CLOCK() - begin) / 1e6
        path = Path("/sys/fs/cgroup") / group[4:] / "cgroup.procs"
        assert not path.exists() or not path.read_text().strip()
        assert all(not Path("/proc", str(pid)).exists() for pid in (facts[0], facts[2]))
        records = {name: get(root, name) for name in
                   ("target", "enter", "exit", "departed", "witness", "refused")
                   if (root / name).exists()}
        for entry in records.values():
            entry["ms"] = round((entry.pop("at") - begin) / 1e6, 3)
        print(json.dumps(dict(mode=mode, stop_ms=round(elapsed, 3), rc=stopped.returncode,
                              records=records, empty=True)), flush=True)
        if mode == "ordered":
            assert stopped.returncode == 0 and elapsed < 3500
            marks = [records[k]["ms"] for k in ("target", "enter", "exit", "departed", "witness")]
            assert marks == sorted(marks) and marks[-1] < elapsed
            assert all(records[k]["foreground"] for k in ("enter", "exit"))
            assert records["witness"]["status"] == 0
        elif mode in ("timeout", "mismatch"):
            assert records["refused"]["reason"] == ("timeout" if mode == "timeout" else "identity")
            assert ("target" in records) == (mode == "timeout") and "witness" not in records


if __name__ == "__main__":
    if not (__debug__ and sys.flags.isolated and os.getuid() != 0):
        raise SystemExit("use isolated unprivileged Python")
    if len(sys.argv) == 3 and sys.argv[1] in ("pane", "launch", "synchronous"):
        folder = Path(sys.argv[2]).resolve(strict=True)
        assert re.fullmatch(r"neuro-edge20-[0-9a-f]{16}", folder.name)
        assert folder.stat().st_uid == os.getuid() and folder.stat().st_mode & 0o777 == 0o700
        local_group(folder, "self")
        sys.exit(globals()[sys.argv[1]](folder))
    else:
        binary, *modes = sys.argv[1:]
        binary = str(Path(binary).resolve(strict=True))
        for test in modes or ("group", "ordered", "mismatch", "timeout"):
            assert test in ("group", "ordered", "mismatch", "timeout")
            run(binary, test)
