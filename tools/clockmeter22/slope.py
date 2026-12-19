"""One bounded real-time input trajectory. No host clock control and no synthetic time jumps."""

import json
import runpy
import socket
import time
from pathlib import Path

m = runpy.run_path("/meter.py")
MS, NS = m["MS"], m["NS"]
stamp = m["stamp"]
rows = m["PATHS"]
snap = m["snapshot"]


def train(sock, center, previous, nonce):
    stamps = []

    def clock():
        stamps.append(stamp())
        return stamps[-1]

    meter = m["Meter"]("permit", clock())
    try:
        for i in range(4):
            time.sleep(0.555)
            p = m["point"](rows[i % 2], nonce + i, center)
            z = meter.issue(p, clock, lambda frame: m["send64"](sock, frame))
            assert z.center == center
            if i:
                m["wait_count"]([previous + i, previous + i])
                assert (snap()[1] == "*") == (i == 3)
        assert len(stamps) == 9
        return snap(), [m["elapsed"](stamps[j], stamps[j + 1]) for j in (1, 3, 5, 7)]
    finally:
        meter.close()


def main():
    m["provision"]()
    with (
        socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock,
        m["receiver"](m["PROFILE"]),
    ):
        initial, wide_lags = train(sock, 610 * MS, 0, 1)
        assert (
            initial[:3] == [[3, 3], "*", "Normal"]
            and Path("permit").read_bytes() == b"spent"
        )
        print(json.dumps({"stage": "initial", "snapshot": initial}), flush=True)
        initial_last = float(m["command"]("tracking")[4])
        origin = time.monotonic_ns()
        prev = None
        narrow_at = None
        frozen_at = [None, None]
        checkpoints = []
        for sec in range(1, 307):
            time.sleep(max(0, (origin + sec * NS - time.monotonic_ns()) / NS))
            row = rows[sec % 2]
            tx = stamp().plus(-row["t4_ns"] - row["read_lag_ns"])
            # Bound progress at the synthetic exchange midpoint, never at the future poll.
            dt = tx.mono + row["t4_ns"] // 2 - origin
            assert 0 < dt < sec * NS + 100 * MS
            applied = min(610 * MS, dt * 2000 // 10**6)
            p = m["fixture"](row, tx, 1000 + sec, 610 * MS, applied)
            now = stamp()
            z = m["measure"](p, now)
            m["link"](prev, p, z, now)
            prev = (tx, z)
            assert z.center == 610 * MS - applied
            if narrow_at is None and z.narrow():
                narrow_at = sec
            # Sensitivity only, replay each saved path at the same accumulated correction.
            residual = []
            for j, path in enumerate(rows):
                at = m["fixture"](
                    path,
                    now.plus(-path["t4_ns"] - path["read_lag_ns"]),
                    5000 + sec * 2 + j,
                    shift=applied,
                )
                a = m["measure"](at, now)
                if frozen_at[j] is None and a.narrow():
                    frozen_at[j] = sec
                residual.append(a.center)
            if sec in (1, 5, 90, 180, 270, 293, 294, 300, 305, 306):
                state = snap()
                assert state[0] == [3, 3] and (
                    state[1] == "*"
                    if sec == 1
                    else state[1:] == ["?", "Not synchronised", 0]
                )
                checkpoints.append([sec, dt, z.center, z.narrow(), residual, state])
                print(
                    json.dumps({"stage": "observe", "sample": checkpoints[-1]}),
                    flush=True,
                )
        assert narrow_at == 294 and frozen_at == [302, None] and z.center == 0
        # The former anchor has expired from the client. A separate narrow probe is mandatory.
        # Test eligibility of both profiles at the plateau, with the original asymmetry.
        frozen = []
        for j, path in enumerate(rows):
            gate = m["Meter"]("permit", stamp())
            try:
                time.sleep(0.555)
                tx = stamp().plus(-path["t4_ns"] - path["read_lag_ns"])
                p = m["fixture"](path, tx, 1500 + j, shift=610 * MS)
                frames = []
                try:
                    gate.issue(
                        p,
                        stamp,
                        lambda frame, frames=frames: frames.append(frame) or len(frame),
                    )
                except ValueError as exc:
                    assert str(exc) == "no-wide" and j == 1
                frozen.append(len(frames))
            finally:
                gate.close()
        assert frozen == [1, 0] and snap()[0] == [3, 3]
        terminal, narrow_lags = train(sock, 0, 3, 2000)
        final_last = float(m["command"]("tracking")[4])
        assert terminal[:3] == [[6, 6], "*", "Normal"]
        print(
            json.dumps(
                {
                    "case": "slope",
                    "initial": initial,
                    "passive": 306,
                    "first_narrow_s": narrow_at,
                    "frozen_first_s": frozen_at,
                    "terminal": terminal,
                    "last_offset_x_s": [initial_last, final_last],
                    "prewrite_gaps_ns": wide_lags + narrow_lags,
                    "plateau_probe_eligibility": frozen,
                    "observed": checkpoints,
                }
            )
        )


main()
