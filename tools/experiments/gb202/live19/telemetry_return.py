"""One event after a confirmed loss, from the existing local collector only.

Call with the availability monitor's read-only reader and a single-use peer
notification. Neither a tunnel nor a returned sample authorizes hardware work.
"""
import datetime as dt
import math
import os
import sqlite3
import subprocess
import zlib


def complete(data, after, now):
    """Use collector UTC. Remote wall time can drift. Busy service is observable."""
    try:
        when = dt.datetime.fromisoformat(data["collected_at_utc"])
        if not (after < when <= now and (now - when).total_seconds() <= 45):
            return False
        if data["schema"] != 1 or data["missing"] != [] or data["xid_journal_ok"] is not True:
            return False
        if any(data.get(k) for k in ("ssh_exit", "poll_error", "miner_parse_error")):
            return False
        if not (data["vm"] and data["clock"] and data["miner"]["srb_state"]):
            return False
        for key in ("running", "waiting"):
            n = float(data["vllm"][f'vllm:num_requests_{key}{{engine="0"}}'])
            if not n.is_integer() or n < 0:
                return False
        cards = [line.split(",") for line in data["gpu"]]
        return (sorted(int(row[0]) for row in cards) == [0, 1, 2, 3]
                and all(len(row) >= 9 and all(math.isfinite(float(x)) for x in row[1:9])
                        for row in cards))
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        return False


def once(directory, after, read, notify):
    """Watch before the first read to include a recovery racing setup or UTC rotation."""
    args = ["inotifywait", "-m", "-e", "create,modify,moved_to,close_write",
            "--include", r"\.sqlite3(-wal)?$", "--format", "%e", "--", directory]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=dict(os.environ, LC_ALL="C")) as events:
        try:
            for line in events.stderr:
                if line.strip() == b"Watches established.":
                    break
            else:
                raise RuntimeError("could not observe telemetry")
            while True:
                now = dt.datetime.now(dt.timezone.utc)
                try:
                    row = read(now)
                except (sqlite3.Error, ValueError, TypeError, zlib.error):
                    row = None  # rotating, malformed, or not yet committed
                if complete(row, after, now):
                    return notify(row["collected_at_utc"])
                if not events.stdout.readline():
                    raise RuntimeError("telemetry observation ended unexpectedly")
        finally:
            events.terminate()
