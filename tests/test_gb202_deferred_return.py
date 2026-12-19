"""Synthetic return-only snapshots. No external commands or access to a service."""

import hashlib
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.deferred_return import check_deferred_return
from experiments.gb202.immediate_return import check_immediate


def stamp(seconds):
    return [float(seconds), int(seconds * 10**9)]


def trace(*, deferred=22, restored=40, generation=8, confirmed=True, incoming=0):
    schedule = dict(enter=1, mapping=2, hold=3, ready=4, go=5, granted=6,
                    complete=10, post=11, release=12, reply=13,
                    deferred=deferred, restored=restored)
    tags = {k: {"t": stamp(t), "inv": "one"} for k, t in schedule.items()}
    tags["hold"].update(gen=7, runtime=2, pid=45)
    tags["hold-intent"] = tags["hold"].copy()
    tags["complete"].update(incoming=incoming, unknown=0)
    tags["post"].update(result="success", exit_code="exited", exit_status="0")
    tags["reply"].update(confirmed=confirmed)
    tags["deferred"].update(gen=generation)
    tags["restored"].update(deferred=True, gen=8, pid=46)
    digest = hashlib.sha256(json.dumps(tags["deferred"], separators=(",", ":")).encode())
    rows = []
    for t, gen, miner, unit, held, busy in (
        (7, 7, "stopped", "active", True, False),
        (16, 7, "stopped", "deactivating", False, False),
        (26, 8, "starting", "deactivating", False, True),
        (35, 8, "running", "deactivating", False, False),
        (restored + 1, 8, "running", "inactive", False, False),
    ):
        seen = {k: deepcopy(v) for k, v in tags.items() if v["t"][0] <= t}
        result = dict(tags=seen, gen=[gen, 2], engine="ready", miner=miner,
                      unit=unit, hold=held, busy=busy)
        rows.append(dict(start=stamp(t), end=stamp(t + .25), result=result))
    rows[-1]["result"]["archive"] = {"deferred": digest.hexdigest()}
    return rows


class DelayedRestart(unittest.TestCase):
    def test_confirmed(self):
        self.assertEqual(check_deferred_return(trace()),
                         dict(busy_snapshots=1, post_to_restored_ns=29_000_000_000,
                              reply_to_restored_ns=27_000_000_000))

    def test_reject_incomplete_or_wrong_restart(self):
        for kwargs in (dict(confirmed=False), dict(generation=7), dict(incoming=1),
                       dict(deferred=12), dict(deferred=26), dict(restored=85),
                       dict(incoming=False)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                check_deferred_return(trace(**kwargs))

    def test_no_early_busy_or_generation_drift(self):
        for index, field, value in (
            (0, "busy", True), (1, "busy", True), (2, "hold", True),
            (1, "miner", "running"), (3, "miner", "stopped"),
            (2, "busy", False), (2, "engine", "unavailable"),
            (3, "gen", [7, 2]), (3, "gen", [8, 3]), (3, "unit", "inactive"),
            (4, "busy", True), (4, "hold", True), (4, "miner", "starting"),
        ):
            rows = trace()
            rows[index]["result"][field] = value
            with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                check_deferred_return(rows)

    def test_preserve_observation_order_and_identity(self):
        for change in (
            lambda r: r[0].update(end=r[1]["start"]),
            lambda r: r[0]["result"]["tags"]["hold"].update(inv="other"),
            lambda r: r[0]["result"]["tags"].update(reply=r[-1]["result"]["tags"]["reply"]),
            lambda r: r[3]["result"]["tags"].pop("deferred"),
            lambda r: r[-1]["result"]["tags"].update(pending={}),
            lambda r: r[-1]["result"]["tags"].pop("deferred"),
            lambda r: r[-1]["result"]["archive"].update(deferred="0" * 64),
            lambda r: r[-1]["result"]["tags"]["restored"].update(pid=0),
            lambda r: r[-1]["result"]["tags"]["restored"].update(pid=45),
            lambda r: r.pop(0),
        ):
            rows = trace()
            change(rows)
            with self.assertRaises(ValueError):
                check_deferred_return(rows)


def immediate(**kwargs):
    rows = trace(**kwargs)
    for row in rows:
        result = row["result"]
        result["busy"] = False
        result["tags"].pop("deferred", None)
    last = rows[-1]["result"]
    last["tags"]["restored"]["deferred"] = False
    last["archive"].clear()
    return rows


class ImmediateRestart(unittest.TestCase):
    def test_confirmed(self):
        self.assertEqual(check_immediate(immediate()),
                         dict(post_to_restored_ns=29_000_000_000,
                              reply_to_restored_ns=27_000_000_000))
        with self.assertRaises(ValueError):
            check_immediate(trace())
        with self.assertRaises(ValueError):
            check_deferred_return(immediate())

    def test_observations_are_evidence(self):
        for change in (
            lambda r: r.pop(0),
            lambda r: r[0]["result"].update(hold=False),
            lambda r: r[1]["result"].update(hold=True),
            lambda r: r[1]["result"]["tags"]["hold"].update(pid=0),
            lambda r: r[2]["result"].update(gen=[8, 3]),
            lambda r: r[2]["result"].update(busy=True),
            lambda r: r[2]["result"].update(unit="inactive"),
            lambda r: r[2]["result"]["tags"].pop("granted"),
            lambda r: r[2].update(start=r[1]["end"]),
            lambda r: r[3]["result"].update(gen=[7, 2], miner="stopped"),
            lambda r: r[-1]["result"].update(miner="starting"),
            lambda r: r[-1]["result"]["tags"]["restored"].update(deferred=True),
        ):
            rows = immediate()
            change(rows)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_immediate(rows)

    def test_return_deadlines_are_strict(self):
        for field, stamp_ns in (("release", 46 * 10**9), ("restored", 85 * 10**9)):
            # Keep all other times in order and all observation contents consistent.
            rows = immediate(restored=86)
            if field == "release":
                rows = [rows[0], rows[-1]]
                rows[-1]["result"]["tags"]["reply"]["t"] = stamp(47)
            tag = rows[-1]["result"]["tags"][field]
            tag["t"] = [stamp_ns / 10**9, stamp_ns]
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "deadline"):
                check_immediate(rows)
            tag["t"][1] -= 1
            check_immediate(rows)


if __name__ == "__main__":
    unittest.main()
