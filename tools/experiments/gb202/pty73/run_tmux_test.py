import argparse
import json
import os
from pathlib import Path
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time


RESPONSE_LIMIT_S = 3.5
STOP_LIMIT_S = 10.0


class ExperimentError(RuntimeError):
    pass


def read_events(path):
    if not path.exists():
        return []
    events = []
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            if index != len(lines) - 1:
                raise
    return events


def public_events(events):
    if not events:
        return []
    start = events[0]["time_monotonic_ns"]
    return [
        {
            "event": event["event"],
            "offset_ms": round((event["time_monotonic_ns"] - start) / 1_000_000, 3),
        }
        for event in events
    ]


def run_scenario(tmux, mode):
    with tempfile.TemporaryDirectory(prefix=f"pty73-{mode}-") as directory:
        root = Path(directory)
        socket = root / "tmux.sock"
        events_path = root / "events.jsonl"
        status_path = root / "exit_status"
        base = [tmux, "-S", str(socket), "-f", "/dev/null"]
        fixture = Path(__file__).with_name("fixture.py")
        inner = ""
        if mode == "control":
            inner = "trap '' TERM; "
        inner += (
            f"{shlex.quote(sys.executable)} {shlex.quote(str(fixture))} "
            f"{shlex.quote(str(events_path))}; rc=$?; "
            f"printf '%s\\n' \"$rc\" > {shlex.quote(str(status_path))}; exit \"$rc\""
        )
        command = f"bash -c {shlex.quote(inner)}"

        def tmux_run(*arguments, check=True):
            return subprocess.run(
                [*base, *arguments],
                check=check,
                capture_output=True,
                text=True,
                timeout=2,
            )

        tmux_run("new-session", "-d", "-s", "pty73", command)
        pidfd = None
        try:
            tmux_run("set-window-option", "-g", "remain-on-exit", "on")
            pane = tmux_run(
                "display-message", "-p", "-t", "pty73", "#{pane_id}"
            ).stdout.strip()
            pane_pid = int(
                tmux_run(
                    "display-message", "-p", "-t", pane, "#{pane_pid}"
                ).stdout
            )
            deadline = time.monotonic() + 1.0
            while not read_events(events_path):
                if time.monotonic() >= deadline:
                    raise ExperimentError(f"{mode}: fixture did not start")
                time.sleep(0.005)
            events = read_events(events_path)
            if events[0]["event"] != "start":
                raise ExperimentError(f"{mode}: unexpected first event")
            group = os.getpgid(pane_pid)
            if group == os.getpgrp() or events[0]["pgid"] != group:
                raise ExperimentError(f"{mode}: fixture is not in the isolated pane group")
            if events[0]["pid"] == pane_pid:
                raise ExperimentError(f"{mode}: fixture did not start below the shell")
            pidfd = os.pidfd_open(events[0]["pid"])
            process_exit = select.poll()
            process_exit.register(pidfd, select.POLLIN)

            signal_started = time.monotonic_ns()
            os.killpg(group, signal.SIGTERM)
            pane_state = None
            while time.monotonic_ns() - signal_started < RESPONSE_LIMIT_S * 1_000_000_000:
                pane_state = tmux_run(
                    "display-message",
                    "-p",
                    "-t",
                    pane,
                    "#{pane_dead}|#{pane_dead_status}|#{pane_dead_signal}",
                ).stdout.strip().split("|")
                events = read_events(events_path)
                names = [event["event"] for event in events]
                if pane_state[0] == "1" and process_exit.poll(0):
                    if mode == "control" and status_path.exists() and "exit" in names:
                        break
                    if mode == "loss" and "hup" in names:
                        break
                time.sleep(0.01)
            elapsed_ns = time.monotonic_ns() - signal_started
            events = read_events(events_path)
            names = [event["event"] for event in events]
            if pane_state is None or pane_state[0] != "1":
                raise ExperimentError(f"{mode}: pane did not exit within 3.5 seconds")
            if not process_exit.poll(0):
                raise ExperimentError(f"{mode}: fixture did not exit within 3.5 seconds")
            elapsed_s = elapsed_ns / 1_000_000_000
            if elapsed_s >= RESPONSE_LIMIT_S or elapsed_s >= STOP_LIMIT_S:
                raise ExperimentError(f"{mode}: response deadline exceeded: {elapsed_s:.3f}s")
            result = {
                "duration_ms": round(elapsed_ns / 1_000_000, 3),
                "events": public_events(events),
                "fixture_exit_status": None,
                "pane_dead_status": pane_state[1] or None,
                "pane_dead_signal": pane_state[2] or None,
            }
            if status_path.exists():
                result["fixture_exit_status"] = int(status_path.read_text().strip())
            if mode == "control":
                if names != ["start", "term_begin", "term_end", "exit"]:
                    raise ExperimentError(f"control: unexpected events: {names}")
                if result["fixture_exit_status"] != 0 or pane_state[1] != "0":
                    raise ExperimentError("control: graceful exit status was not preserved")
            else:
                if "term_begin" not in names or "hup" not in names:
                    raise ExperimentError(f"loss: TERM/HUP sequence is incomplete: {names}")
                if names.index("term_begin") > names.index("hup"):
                    raise ExperimentError("loss: HUP preceded the TERM handler")
                if "term_end" in names or "exit" in names or status_path.exists():
                    raise ExperimentError("loss: TERM handler completed despite HUP")
                if pane_state[2] not in {str(signal.SIGTERM), "TERM", "SIGTERM"}:
                    raise ExperimentError("loss: pane leader did not exit by SIGTERM")
            return result
        finally:
            if socket.exists():
                tmux_run("kill-server", check=False)
            if pidfd is not None:
                os.close(pidfd)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tmux", default=shutil.which("tmux"))
    arguments = parser.parse_args()
    if not arguments.tmux:
        parser.error("tmux is required; pass --tmux with the locally extracted binary")
    tmux = str(Path(arguments.tmux).resolve())
    version = subprocess.run(
        [tmux, "-V"], check=True, capture_output=True, text=True, timeout=2
    ).stdout.strip()
    result = {
        "tmux_version": version,
        "term_handler_delay_ms": 200,
        "explicit_hup_sent_by_runner": False,
        "control": run_scenario(tmux, "control"),
        "loss": run_scenario(tmux, "loss"),
    }
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
