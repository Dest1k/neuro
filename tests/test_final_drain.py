"""Replay synthetic per-worker stdout. No worker, network, GPU or proof verdict."""

import hashlib
import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_resident_loopback as probe
import fleet_drain

MS = 1_000_000
GEOMETRY = probe.FleetGeometry.select(panel_mode="compact")
GRID = GEOMETRY.tiles_per_attempt
DEVICES = [3, 0, 1, 2]


def progress(ms, attempts, duty=0):
    return f"NPROG1 {ms * MS} {attempts * GRID} {duty}"


def capture(
    *,
    seen=219,
    credit=218,
    attempts=3,
    extra=(),
    closed=320,
    stale=None,
    generation=None,
    done=195,
    ack=None,
    renewal=None,
    after_close=(),
):
    """credit is the unlogged time of the counter change, in ms."""
    ack = seen * MS + 567 if ack is None else ack
    lines = [
        "NDRAIN1 1 1 0 0 0 2",
        progress(3, 0),
        f"NDRAIN1 2 {12 * MS} 0 0 0 {13 * MS}",
        progress(20, 0),
        progress(60, 0),
        f"NRESUME1 3 {110 * MS} {105 * MS} 0",
        progress(120, 1, 1000),
        progress(160, 2, 1000),
        f"NDRAIN1 4 {seen * MS} {180 * MS} {181 * MS} {done * MS} {ack}",
    ]
    if stale:
        lines.append(stale)
    lines.append(progress(225, 2 + (credit <= 225)))
    if renewal is not None:
        lines.append(f"NDRAIN1 5 {252 * MS} {180 * MS} {181 * MS} {renewal * MS} {253 * MS}")
    lines.extend([progress(260, 2 + (credit <= 260)), *extra])
    if closed is not None:
        lines.append(f"NPIPE1 CLOSED {closed * MS}")
    lines.extend(after_close)
    if generation is not None:
        for i, line in enumerate(lines):
            if line.startswith("NDRAIN1 "):
                *_, completed, at = line.split()
                count = 0 if int(completed) == 0 else (2 + (credit * MS <= int(at))) * GRID
                lines[i] = line.replace("NDRAIN1", "NDRAIN2") + f" {count} {generation}"
    # Delayed diagnostic output. The timestamps, not the print time, delimit verify.
    lines.append("NHIT1 " + " ".join(str(t * MS) for t in (195, 196, 208, 218, 220, 221, 223)))
    counts = [1, attempts, attempts * GRID, 1, 1, 1, 0, 0, 0]
    lines.append(
        (
            "Сеанс завершён. Заданий {}, попыток {}, тайлов {}, найдено {}, "
            "отправлено {}, принято {}, отклонено {}, устарело {}, без ответа {}."
        ).format(*counts)
    )
    return ("\n".join(lines) + "\n").encode(), counts


class FinalDrainTests(unittest.TestCase):
    def fixture(self, *, phase="warm_hold", shutdown=315, snapshots=False, common=None, **variant):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        frames = []
        for seq, (ms, duty) in enumerate(((10, 0), (100, 1000), (200, 0), (250, 0)), 2):
            start = ms * MS
            frames.append(
                {
                    "start_ns": start,
                    "end_ns": start + MS,
                    "sequences": {str(d): seq for d in DEVICES},
                    "duty": [duty] * 4,
                    "writes": {
                        str(d): [start + i * 1000, start + (i + 1) * 1000] for i, d in enumerate(DEVICES)
                    },
                }
            )
        phases = [
            {"name": name, "frame": i, "last_ns": end * MS, "workers": {}}
            for i, (name, end) in enumerate((("cold", 80), ("warmup", 190), (phase, 300)))
        ]
        if phase == "warm_hold":
            phases[-1]["request_in_ns"] = 199 * MS
        report = dict(asdict(GEOMETRY), frames=frames, phases=phases, devices=DEVICES, workers={})
        if snapshots:
            report["drain_generations"] = {str(d): f"{d + 1:032x}" for d in DEVICES}
        if shutdown is not None:
            report["pipe_shutdown_ns"] = shutdown * MS
        for d in DEVICES:
            key = str(d)
            (root / key).mkdir()
            generation = report.get("drain_generations", {}).get(key)
            args = dict(common or {})
            if d == 2:
                args.update(variant)
            data, counts = capture(generation=generation, **args)
            if shutdown is None:
                data = data.split(b"NPIPE1")[0]
            else:
                self.assertTrue(probe._totals_match(data, counts))
            (root / key / "output").write_bytes(data)
            report["workers"][key] = {"pid": 100 + d, "counters": counts} if shutdown is not None else {}
        return root, report

    def records(self, root, report):
        return fleet_drain._records(
            root / "2" / "output",
            fleet_drain._commands(report["frames"], DEVICES.index(2), "2"),
            shutdown_ns=report.get("pipe_shutdown_ns"),
        )

    def test_drain4_archived_holds(self):
        data = (
            Path(__file__).resolve().parents[1] / "docs" / "gb202-drain4-20261218.jsonl"
        )
        raw = data.read_bytes()
        self.assertEqual(
            hashlib.sha256(raw).hexdigest(),
            "85d440848661e167499f227ac8cbaba0404b55b7bf55c51e5584479b107ff817",
        )
        for line in raw.splitlines():
            case = json.loads(line)
            with self.subTest(version=case["version"], case=case["case"]):
                root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                (root / "0").mkdir()
                (root / "0/output").write_bytes(
                    ("\n".join(case["lines"]) + "\n").encode()
                )
                report = dict(
                    asdict(GEOMETRY),
                    devices=[0],
                    drain_generations={"0": case["generation"]},
                    frames=case["frames"],
                    phases=case["phases"],
                )
                # The two delayed cases cannot be distinguished by receipt time alone.
                commands = fleet_drain._commands(report["frames"], 0, "0")
                records, snapshots = fleet_drain._record_bytes(
                    (root / "0/output").read_bytes(),
                    commands,
                    generation=case["generation"],
                )
                self.assertEqual(snapshots[5], 2 * GRID)
                if 4 in records:
                    end = report["frames"][2]["writes"]["0"][1]
                    stamp = records[4][-1]
                    sync, lo, hi, received = case["deliveries"]["4"]
                    self.assertTrue(stamp <= sync <= lo <= hi <= received)
                    self.assertEqual(stamp - end >= 350 * MS, case["case"] == "reclaim")
                    self.assertEqual(
                        received - end >= 350 * MS, case["case"] != "normal"
                    )
                if case["case"] == "normal":
                    probe._audit(root, report)
                    worker = report["phases"][-1]["workers"]["0"]
                    self.assertEqual(
                        (worker["sequence"], worker["ack_tiles"]), (4, 2 * GRID)
                    )
                elif case["case"] == "sink":
                    # The ACK stamp was fresh, but delivery and progress were delayed.
                    with self.assertRaisesRegex(
                        RuntimeError, "insufficient progress coverage"
                    ):
                        probe._audit(root, report)
                else:
                    why = (
                        "expired drain ACK"
                        if case["version"] == "base"
                        else "missing exact drain ACK"
                    )
                    with self.assertRaisesRegex(RuntimeError, why):
                        probe._audit(root, report)

    def test_observer_cannot_read_before_broadcast_ends(self):
        root, report = self.fixture(snapshots=True)
        report["observe_drain"] = True
        phase = report["phases"][-1]
        frame = report["frames"][phase["frame"]]
        frame["end_ns"] = 220 * MS
        phase["reads"] = {}
        for key in report["workers"]:
            raw = (root / key / "output").read_bytes()
            line = next(r for r in raw.splitlines(keepends=True) if r.startswith(b"NDRAIN2 4 "))
            self.assertLess(int(line.split()[6]), frame["end_ns"] - 1)
            phase["reads"][key] = {
                "read_ns": frame["end_ns"],
                "end_offset": raw.index(line) + len(line),
                "line_sha256": hashlib.sha256(line).hexdigest(),
            }
        probe._audit(root, report)
        phase["reads"]["0"]["read_ns"] -= 1
        with self.assertRaisesRegex(ValueError, "wrong drain read time"):
            probe._audit(root, report)

    def test_ack_age_uses_the_worker_write_and_observation(self):
        frame = {
            "start_ns": 0,
            "end_ns": 800 * MS,
            "writes": {"0": [10 * MS, 20 * MS], "1": [410 * MS, 420 * MS]},
        }
        # A long broadcast to other workers does not age the last worker's HOLD.
        probe._check_hold_ack(frame, "1", 425 * MS, 770 * MS - 1)
        with self.assertRaisesRegex(RuntimeError, "expired drain ACK"):
            probe._check_hold_ack(frame, "1", 425 * MS, 770 * MS)
        # The reader saw the frame before the writer logged its return.
        probe._check_hold_ack(frame, "0", 11 * MS, 361 * MS - 1)
        with self.assertRaisesRegex(RuntimeError, "expired drain ACK"):
            probe._check_hold_ack(frame, "0", 11 * MS, 361 * MS)
        with self.assertRaisesRegex(RuntimeError, "wrong HOLD write interval"):
            probe._check_hold_ack(frame, "1", 400 * MS, 430 * MS)
        with self.assertRaisesRegex(RuntimeError, "missing HOLD write bounds"):
            probe._check_hold_ack(frame, "2", 425 * MS, 430 * MS)

    def test_ack_age_covers_observed_renewals(self):
        root, report = self.fixture(
            renewal=195,
            shutdown=None,
            common={"extra": [progress(t, 3) for t in (400, 560, 610)]},
        )
        report["phases"][-1]["last_ns"] = 630 * MS
        probe._audit(root, report)
        log = root / "2/output"
        lines = log.read_text().splitlines()
        line = next(s for s in lines if s.startswith("NDRAIN1 5 "))
        lines.remove(line)
        stamp = report["frames"][-1]["writes"]["2"][1] + 350 * MS
        lines.insert(
            lines.index(progress(610, 3)), line.rsplit(" ", 1)[0] + f" {stamp}"
        )
        log.write_text("\n".join(lines) + "\n")
        with self.assertRaisesRegex(RuntimeError, "expired drain ACK"):
            probe._audit(root, report)

    def test_last_hold_and_final_without_resume(self):
        for phase in ("warm_hold", "final"):
            with self.subTest(phase=phase):
                root, report = self.fixture(phase=phase, renewal=195)
                events = self.records(root, report)
                self.assertEqual(list(events), [2, 3, 4, 5])
                self.assertEqual(events[5][1:4], events[4][1:4])
                probe._audit(root, report)
                worker = report["phases"][-1]["workers"]["2"]
                self.assertEqual(
                    (worker["ack_ns"], worker["first_tiles"], worker["last_tiles"]),
                    (219 * MS + 567, 3 * GRID, 3 * GRID),
                )

    def test_proof_timing_is_independent_of_compute_ack(self):
        # Current slow path and a synthetic ACK during verification. Neither is a proof verdict.
        # The second fixture counts completed compute at callback return.
        # Verification still finishes at 218 ms in both, even if the ACK is earlier.
        for seen, tiles_at, overlap in ((219, 218, 10), (210, 195, 2)):
            with self.subTest(seen=seen):
                root, report = self.fixture(seen=seen, credit=tiles_at)
                probe._audit(root, report)
                hits = {
                    key: probe.parse_hits((root / key / "output").read_bytes(), 1)
                    for key in report["workers"]
                }
                probe._attribute(report, hits)
                worker = report["phases"][-1]["workers"]["2"]
                self.assertEqual(worker["ack_ns"], seen * MS + 567)
                self.assertEqual(worker["hit"]["overlap_ns"]["verify"], overlap * MS)
                self.assertEqual(hits["2"][worker["done_ns"]][3], 218 * MS)
                self.assertEqual(worker["hit"]["stage_ns"]["verify"], 10 * MS)

    def test_first_zero_sample_does_not_identify_credit_at_ack(self):
        before, after = 218, 222  # ACK 219 ms + 567 ns, first observation 225 ms.
        self.assertEqual(capture(credit=before), capture(credit=after))
        for credit in (before, after):
            root, report = self.fixture(credit=credit)
            self.assertEqual(self.records(root, report)[4][-1], 219 * MS + 567)
            probe._audit(root, report)
            active, held = report["phases"][-2:]
            self.assertEqual(active["workers"]["2"]["last_tiles"], 2 * GRID)
            self.assertEqual(held["workers"]["2"]["first_tiles"], 3 * GRID)

    def test_in_hold_growth_between_samples(self):
        # Credit after the first held sample changes the observable bytes.
        self.assertNotEqual(capture(credit=218), capture(credit=245))
        with self.assertRaisesRegex(RuntimeError, "work during HOLD"):
            probe._audit(*self.fixture(credit=245))

    def test_exact_snapshot_distinguishes_pre_and_post_ack_growth(self):
        root, report = self.fixture(snapshots=True, credit=218, renewal=195)
        probe._audit(root, report)
        self.assertEqual(report["phases"][-1]["workers"]["2"]["ack_tiles"], 3 * GRID)
        with self.assertRaisesRegex(RuntimeError, "between ACK and first held sample"):
            probe._audit(*self.fixture(snapshots=True, credit=222))
        with self.assertRaises(ValueError):
            probe._audit(*self.fixture(snapshots=True, credit=222, renewal=195))

    def test_required_snapshot_cannot_be_substituted(self):
        root, report = self.fixture(snapshots=True)
        path = root / "2" / "output"
        original = path.read_bytes()
        line = next(r for r in original.splitlines() if r.startswith(b"NDRAIN2 4 "))
        for replacement in (
            line.rsplit(b" ", 1)[0],
            line + b" 0",
            line.rsplit(b" ", 2)[0].replace(b"NDRAIN2", b"NDRAIN1"),
            line.replace(str(3 * GRID).encode(), b"-1"),
            line.replace(b"NDRAIN2", b"NDRAIN1"),
        ):
            path.write_bytes(original.replace(line, replacement))
            with self.subTest(row=replacement), self.assertRaises(ValueError):
                probe._audit(root, report)
        path.write_bytes(original)
        report["drain_generations"]["2"] = report["drain_generations"]["0"]
        with self.assertRaisesRegex(RuntimeError, "generations"):
            probe._audit(root, report)
        del report["drain_generations"]
        with self.assertRaises(ValueError):
            probe._audit(root, report)

    def test_no_gap_before_shutdown(self):
        probe._audit(*self.fixture(shutdown=460, common={"closed": None}))
        probe._audit(*self.fixture(shutdown=600, common={"closed": 601, "extra": [progress(440, 3)]}))
        with self.assertRaisesRegex(RuntimeError, "final hold coverage gap"):
            probe._audit(*self.fixture(shutdown=461, common={"closed": 462}))
        root, report = self.fixture()
        report["phases"][-1]["last_ns"] = float(300 * MS)
        with self.assertRaisesRegex(RuntimeError, "final hold order"):
            probe._audit(root, report)

    def test_footer_only_growth(self):
        with self.assertRaisesRegex(RuntimeError, "work after final ACK"):
            probe._audit(*self.fixture(attempts=4))

    def test_records_reject_stale_resume_and_inverted_completion(self):
        for case in (
            {"stale": f"NRESUME1 3 {235 * MS} {230 * MS} {195 * MS}"},
            {"stale": f"NRESUME1 5 {259 * MS} {254 * MS} {195 * MS}"},
            {"renewal": 196},
            {"done": 220},
            {"ack": 218 * MS},
            {"closed": 314},
        ):
            with self.subTest(case=case):
                args = self.fixture(**case)
                with self.assertRaises(ValueError):
                    self.records(*args)
                with self.assertRaises(ValueError):
                    probe._audit(*args)

    def test_no_drain_after_closed_even_with_a_published_zero(self):
        row = f"NDRAIN1 5 {321 * MS} {180 * MS} {181 * MS} {195 * MS} {322 * MS}"
        args = self.fixture(after_close=[row])
        with self.assertRaises(ValueError):
            self.records(*args)
        with self.assertRaises(ValueError):
            probe._audit(*args)

    def test_live_hold_and_shutdown_boundary(self):
        probe._audit(*self.fixture(shutdown=None), through_ns=310 * MS)
        probe._audit(*self.fixture(shutdown=300, closed=300))
        probe._audit(*self.fixture(closed=None, extra=[progress(305, 3)]))
        probe._audit(
            *self.fixture(extra=[progress(305, 3), progress(316, 3, -1)], after_close=[progress(330, 3, -1)])
        )

    def test_shutdown_before_phase_end(self):
        with self.assertRaisesRegex(RuntimeError, "final hold order"):
            probe._audit(*self.fixture(shutdown=280, closed=281))

    def test_final_frame_must_end_within_hold(self):
        root, report = self.fixture()
        report["frames"][-1]["end_ns"] = 301 * MS
        with self.assertRaisesRegex(RuntimeError, "final hold order"):
            probe._audit(root, report)

    def test_unobserved_tail_growth_with_unchanged_footer(self):
        for stamp in (300, 305, 316, 330):
            with self.subTest(stamp=stamp), self.assertRaisesRegex(RuntimeError, "progress after final hold"):
                samples = [progress(stamp, 4)]
                args = self.fixture(extra=samples) if stamp < 320 else self.fixture(after_close=samples)
                probe._audit(*args)

    def test_unobserved_tail_permit(self):
        for stamp, duty in ((305, 1000), (305, -1), (315, 1000), (315, -2)):
            with (
                self.subTest(stamp=stamp, duty=duty),
                self.assertRaisesRegex(RuntimeError, "progress after final hold"),
            ):
                probe._audit(*self.fixture(extra=[progress(stamp, 3, duty)]))
        with self.assertRaisesRegex(RuntimeError, "progress after final hold"):
            probe._audit(*self.fixture(after_close=[progress(330, 3, -2)]))


if __name__ == "__main__":
    unittest.main()
