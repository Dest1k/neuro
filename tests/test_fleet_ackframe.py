"""Synthetic ACK framing: complete records, tails and final reader decisions."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bench_resident_loopback
import fleet_drain


GENERATION = "0123456789abcdef0123456789abcdef"
RESUME = b"NRESUME1 3 350000650 350000620 230\n"


def target(version=2, *, lf=True):
    ending = "\n" if lf else ""
    if version == 2:
        return f"NDRAIN2 2 250 210 220 230 260 61440 {GENERATION}{ending}".encode("ascii")
    return f"NDRAIN1 2 250 210 220 230 260{ending}".encode("ascii")


class AckFrameTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "0").mkdir()

    def direct(self, line, *, resume=True):
        commands = {2: (100, 200, 0), 3: (350000600, 350000610, 1000)}
        suffix = RESUME if resume else b""
        return fleet_drain._record_bytes(line + suffix, commands, generation=GENERATION)

    def manifest(self):
        batch = [dict(request_in_ns=50, epoch=1, start_ns=400, first_ns=450, done_ns=450)]
        return dict(
            devices=[0],
            frames=[
                dict(reason="request", start_ns=100, end_ns=200, sequences={"0": 2}, duty=[0]),
                dict(reason="idle", start_ns=350000600, end_ns=350000610, sequences={"0": 3}, duty=[1000]),
            ],
            calls=[dict(controlled=True, batch=batch)],
            drains=[dict(sequences={"0": 2}, epoch=1, request_in_ns=50,
                         publish_start_ns=60, inhibit_published_ns=300, request_end_ns=500)],
            drain_events=True,
            decode=False,
            workers={"0": dict(exit=0, error=None, pid=123)},
        )

    def final(self, line, data=None, *, resume=True):
        suffix = RESUME if resume else b""
        (self.root / "0" / "output").write_bytes(line + suffix)
        return fleet_drain.read_drains(self.root, data or self.manifest())

    def test_complete_record_direct_and_final(self):
        events, snapshots = self.direct(target())
        self.assertEqual(events[2], [250, 210, 220, 230, 260])
        self.assertEqual(events[3], [350000650, 350000620, 230])
        self.assertEqual(snapshots, {2: 61440})
        workers = self.final(target(1))[0]["workers"]
        self.assertEqual(len(workers), 1)
        worker = workers[0]
        self.assertEqual(
            {key: worker[key] for key in (
                "device", "pid", "sequence", "hold_seen_ns", "last_admitted_ns",
                "last_submit_ns", "last_done_ns", "drained_ack_ns", "resume_grant_ns",
                "resume_first_admitted_ns", "resume_first_done_ns", "idle_first_done_ns",
                "admissions_after_hold", "activity_after_drain", "cuda_errors")},
            dict(device=0, pid=123, sequence=2, hold_seen_ns=250, last_admitted_ns=210,
                 last_submit_ns=220, last_done_ns=230, drained_ack_ns=260,
                 resume_grant_ns=350000600, resume_first_admitted_ns=350000620,
                 resume_first_done_ns=350000650, idle_first_done_ns=350000650,
                 admissions_after_hold=0, activity_after_drain=0, cuda_errors=0),
        )

    def test_missing_last_record_is_not_success(self):
        events, snapshots = self.direct(b"")
        self.assertNotIn(2, events)
        self.assertEqual(snapshots, {})
        with self.assertRaises(KeyError):
            self.final(b"")

    def test_partial_record_fails_closed(self):
        partial2 = b"NDRAIN2 2 250 210 220\n"
        partial1 = b"NDRAIN1 2 250 210 220\n"
        with self.assertRaises(ValueError):
            self.direct(partial2)
        with self.assertRaises(ValueError):
            self.final(partial1)

    def test_concatenated_records_are_strictly_rejected(self):
        with self.assertRaises(ValueError):
            self.direct(target(lf=False))
        with self.assertRaises(ValueError):
            self.final(target(1, lf=False))

    def test_direct_ack_at_eof_requires_lf_for_both_versions(self):
        commands = {2: (100, 200, 0)}
        for version, generation in ((1, None), (2, GENERATION)):
            with self.subTest(version=version):
                ack = target(version, lf=False)
                with self.assertRaises(ValueError):
                    fleet_drain._record_bytes(ack, commands, generation=generation)
                events, snapshots = fleet_drain._record_bytes(ack + b"\n", commands, generation=generation)
                self.assertEqual(events, {2: [250, 210, 220, 230, 260]})
                self.assertEqual(snapshots, {} if version == 1 else {2: 61440})

    def test_interim_audit_requires_lf_even_on_a_hold_renewal(self):
        # Replay the pre-grant audit twice on one growing file. The required
        # phase-opening ACK and both progress samples already have their LF.
        report = dict(
            devices=[0], cols=1024, drain_generations={"0": GENERATION},
            phases=[dict(name="cold", frame=0, last_ns=200, workers={})],
            frames=[
                dict(start_ns=100, end_ns=110, sequences={"0": 2}, writes={"0": [101, 109]}, duty=[0]),
                dict(start_ns=210, end_ns=220, sequences={"0": 3}, writes={"0": [211, 219]}, duty=[0]),
            ],
        )
        log = self.root / "0" / "output"
        log.write_bytes(
            f"NDRAIN2 2 120 0 0 0 130 0 {GENERATION}\n"
            "NPROG1 140 0 0\nNPROG1 160 0 0\n"
            f"NDRAIN2 3 230 0 0 0 240 0 {GENERATION}".encode("ascii")
        )
        with self.assertRaises(ValueError):
            bench_resident_loopback._audit(self.root, report, through_ns=300)
        with log.open("ab") as stream:
            stream.write(b"\n")
        bench_resident_loopback._audit(self.root, report, through_ns=300)
        self.assertEqual(report["phases"][0]["first_ns"], 130)

    def test_final_hold_after_resume_requires_lf(self):
        # A lone ACK would fail even with LF because read_drains needs a resume.
        data = self.manifest()
        data["frames"].append(dict(reason="hold", start_ns=350000700, end_ns=350000710,
                                   sequences={"0": 4}, duty=[0]))
        raw = target(1) + RESUME + b"NDRAIN1 4 350000720 350000620 350000630 350000650 350000730"
        with self.assertRaises(ValueError):
            self.final(raw, data, resume=False)
        workers = self.final(raw + b"\n", data, resume=False)[0]["workers"]
        self.assertEqual([w["resume_first_done_ns"] for w in workers], [350000650])

    def test_pipe_close_requires_lf_with_valid_shutdown(self):
        data = self.manifest()
        data.update(pipe=True, pipe_shutdown_ns=350000700)
        raw = target(1) + RESUME + b"NPIPE1 CLOSED 350000710"
        with self.assertRaises(ValueError):
            self.final(raw, data, resume=False)
        workers = self.final(raw + b"\n", data, resume=False)[0]["workers"]
        self.assertEqual([w["drained_ack_ns"] for w in workers], [260])

    def test_unterminated_resume_after_complete_ack_is_rejected(self):
        with self.subTest(reader="direct"), self.assertRaises(ValueError):
            self.direct(target() + RESUME[:-1], resume=False)
        with self.subTest(reader="final"), self.assertRaises(ValueError):
            self.final(target(1) + RESUME[:-1], resume=False)

    def test_unterminated_non_control_output_keeps_complete_records(self):
        trailer = b"NPROG1 350000700 61440 0"
        events, snapshots = self.direct(target() + RESUME + trailer, resume=False)
        self.assertIn(2, events)
        self.assertIn(3, events)
        self.assertEqual(snapshots, {2: 61440})
        workers = self.final(target(1) + RESUME + trailer, resume=False)[0]["workers"]
        self.assertEqual(len(workers), 1)

    def test_complete_record_before_nonzero_exit_is_not_final_success(self):
        events, _ = self.direct(target())
        self.assertIn(2, events)
        data = self.manifest()
        data["workers"]["0"] = dict(exit=7, error="synthetic worker failure", pid=123)
        with self.assertRaises(ValueError):
            self.final(target(1), data)

    def test_read_drains_does_not_forward_generation(self):
        events, _ = self.direct(target())
        self.assertIn(2, events)
        with self.assertRaises(ValueError):
            self.final(target())


if __name__ == "__main__":
    unittest.main()
