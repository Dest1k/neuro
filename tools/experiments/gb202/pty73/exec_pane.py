"""Linux CPU model. Each run owns a foreground tmux server and one exec pane."""
import json
import os
from pathlib import Path
import select
import shlex
import signal
import subprocess
import sys
import tempfile
import time

TERM, HUP = signal.SIGTERM, signal.SIGHUP


def pane(root):
    # Observe signal metadata synchronously. Do not send HUP or infer GPU state.
    signal.pthread_sigmask(signal.SIG_BLOCK, {TERM, HUP})
    pid = os.getpid()
    if not pid == os.getsid(0) == os.getpgrp() == os.tcgetpgrp(0):
        raise SystemExit("fixture must be the foreground session leader")
    (root / "ready").write_text(str(pid))
    first = signal.sigtimedwait({TERM, HUP}, 3)
    if first is None or first.si_signo != TERM:
        raise SystemExit("missing TERM")
    start = time.monotonic_ns()
    (root / "term").touch()
    event = signal.sigtimedwait({HUP}, 0.2)
    elapsed = time.monotonic_ns() - start
    try:
        foreground = os.tcgetpgrp(0) == pid
    except OSError:
        foreground = False
    result = dict(wait_ms=round(elapsed / 1e6, 3), foreground=foreground,
                  hup=event is not None, complete=event is None)
    if event:
        result.update(code=event.si_code, kernel_pid=event.si_pid == 0,
                      from_server=event.si_pid == os.getppid())
    (root / "result").write_text(json.dumps(result))
    # A recorded HUP truncates this model's wait by construction.
    return 0


def wait_file(path, timeout=1.5):
    end = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() >= end:
            raise TimeoutError(path.name)
        time.sleep(0.001)


def trial(tmux, early):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sock = root / "private.sock"
        cli = [tmux, "-S", str(sock), "-f", "/dev/null"]
        env = dict(PATH="/usr/bin:/bin", HOME=tmp, SHELL="/bin/sh", TERM="xterm",
                   LD_LIBRARY_PATH=os.getenv("LD_LIBRARY_PATH", ""))
        server = subprocess.Popen([*cli, "-D"], env=env, cwd=tmp,
                                  stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            wait_file(sock)
            cmd = "exec " + shlex.join([sys.executable, "-IBS", str(Path(__file__).resolve()),
                                        "--pane", tmp])
            values = subprocess.check_output(
                [*cli, "new-session", "-d", "-P", "-F", "#{pid} #{pane_pid}", cmd],
                env=env, cwd=tmp, timeout=2, text=True)
            server_id, pid = map(int, values.split())
            wait_file(root / "ready")
            if server_id != server.pid or server.poll() is not None:
                raise RuntimeError("unexpected server")
            fd = os.pidfd_open(pid)
            try:
                if pid != int((root / "ready").read_text()) or os.getppid() == pid:
                    raise RuntimeError("unexpected pane")
                exited = select.poll()
                exited.register(fd, select.POLLIN)
                signal.pidfd_send_signal(fd, TERM)
                wait_file(root / "term")
                if early:
                    server.terminate()
                if not exited.poll(3000):
                    raise TimeoutError("fixture exit")
                result = json.loads((root / "result").read_text())
                result["server_term_before_exit"] = early
                return result
            finally:
                os.close(fd)
        finally:
            if server.poll() is None and not early:
                server.terminate()
            try:
                server.wait(timeout=2)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                raise


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--pane":
        raise SystemExit(pane(Path(sys.argv[2])))
    if len(sys.argv) != 2:
        raise SystemExit("pass the path to the tmux executable")
    binary = str(Path(sys.argv[1]).resolve())
    for early in (False, True):
        print(json.dumps(trial(binary, early), sort_keys=True), flush=True)
