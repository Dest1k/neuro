"""Read one complete TCG serial capture. Never import the application."""

import hashlib
import json
import re
import sys
from pathlib import Path


def bus(point):
    return (
        f"BUS {point} owner=0 masked=1 inactive=1 pid=0 job=0 restarts=0 last_start=0"
    )


def delivery(label):
    events = [{"choices": [{"delta": {"content": f"{label}{i}"}}]} for i in range(64)]
    text = "".join(
        "data: " + json.dumps(item, separators=(",", ":")) + "\n\n" for item in events
    )
    body = (text + "data: [DONE]\n\n").encode()
    header = (
        "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
        f"Connection: close\r\nContent-Length: {len(body)}\r\n\r\n"
    )
    wire = header.encode() + body
    return (
        f"DELIVERY {label} bytes {len(wire)} sha256 {hashlib.sha256(wire).hexdigest()}"
    )


def review(data):
    text = data.decode("utf-8").replace("\r", "")
    if any(
        s in text
        for s in ("timesync1", "timesyncd", "Traceback", "Kernel panic", "Exception")
    ):
        raise ValueError("unexpected service activity or error")
    lines = text.splitlines()
    if not (
        lines
        and re.fullmatch(r"GUEST 6\.8\.0-155-generic (tsc|tsc-early) lo", lines[0])
        and sum(line.startswith("GUEST ") for line in lines) == 1
        and text.count("systemd 255.4-1ubuntu8.18 running in system mode") == 1
        and text.count("Detected virtualization qemu.") == 1
        and text.count("CLOCKAPI4_END") == 1
        and text.count("BUS ") == 5
        and text.count("gate event=") == 9
        and text.count("DELIVERY ") == 2
        and text.count("CONTROL ") == 1
    ):
        raise ValueError("invalid guest or event count")
    start = lines.index(bus("before"))
    # Allow normal systemd startup diagnostics, but no earlier trial or shutdown.
    if any(
        line.lstrip().startswith(
            ("BOOT ", "RETRY ", "Retrying ", "RETURN ", "DENY ", "AUDIT ")
        )
        or "reboot:" in line
        for line in lines[:start]
    ):
        raise ValueError("unexpected event before initial bus observation")
    rows = lines[start:]
    expected = [
        bus("before"),
        "gate event=miner_resumed generation=1",
        "BOOT ready recovered armed invalid=401 started=1",
        "gate event=request_admitted request=A",
        bus("delegated"),
        delivery("delegated"),
        "gate event=miner_paused confirmed=yes mode=hot",
        "gate event=request_admitted request=B",
        bus("paused"),
        "Retrying unacknowledged coordinator completions",
        delivery("paused"),
        "RETRY lost_ack=1 blocked=503 retry_ms RETRY_MS pending=0",
        bus("settled"),
        "gate event=miner_resumed generation=2",
        "RETURN idle_ms IDLE_MS generation=2",
        "gate event=miner_paused confirmed=no",
        "gate event=miner_emergency_stop reason=miner_pause_unconfirmed",
        "gate event=miner_stopped confirmed=no",
        "gate event=miner_stopped confirmed=yes",
        "DENY pause=0 quiesce=0 status=503 renders=3 generations=2 clean_stop=1",
        "CONTROL boot,recover,start-miner,reserve,admit,release,reserve,admit,release,release,reserve,release,stop-miner",
        "AUDIT forbidden=0 CAP_SYS_TIME=0",
        bus("after"),
        "CLOCKAPI4_END rc=0",
    ]
    if len(rows) != len(expected) + 1 or not re.fullmatch(
        r"\[\s*\d+\.\d+\] reboot: Power down", rows[-1]
    ):
        raise ValueError("incomplete or additional events")
    ids = re.findall(r" request=([0-9a-f]{32})$", text, flags=re.MULTILINE)
    if len(ids) != 2 or ids[0] == ids[1]:
        raise ValueError("expected two distinct admissions")
    retry = re.fullmatch(
        r"RETRY lost_ack=1 blocked=503 retry_ms (\d+) pending=0", rows[11]
    )
    idle = re.fullmatch(r"RETURN idle_ms (\d+) generation=2", rows[14])
    if not retry or not idle or int(retry[1]) < 1000 or int(idle[1]) < 10000:
        raise ValueError("bad deadline")
    for number, (row, want) in enumerate(zip(rows[:-1], expected, strict=True)):
        if want.startswith("gate "):
            row, n = re.subn(r" wall=\d+\.\d+", "", row)
            if n != 1:
                raise ValueError("unexpected journal format")
            row = row.replace(ids[0], "A").replace(ids[1], "B")
        if row != want.replace("RETRY_MS", retry[1]).replace("IDLE_MS", idle[1]):
            raise ValueError(f"mismatch at event {number}")
    return {
        "log_sha256": hashlib.sha256(data).hexdigest(),
        "retry_ms": int(retry[1]),
        "resume_after_deadline_ms": int(idle[1]) - 10000,
        "bus_samples": 5,
        "deliveries": [delivery(label) for label in ("delegated", "paused")],
        "scope": "guest-application-only",
        "utc_verified": False,
        "hardware_admitted": False,
    }


if __name__ == "__main__":
    print(json.dumps(review(Path(sys.argv[1]).read_bytes()), indent=2))
