"""Offline regression checks for the PREPRESUME1 trace reader."""
from pathlib import Path
import runpy
import unittest


reader = runpy.run_path(str(Path(__file__).with_name("prepresume.py")))
parse = reader["parse"]
GEN = "1" * 32


def sample(resume):
    # Artificial timestamps for parser tests only.
    scenario = "resume" if resume else "resume_hold"
    lines = [
        "rayon 2", f"group {scenario} {GEN}",
        "command 1 1 2 0", "command 2 5 6 1000",
        "command 3 8 9 0", "command 4 15 16 1000",
        f"NDRAIN2 1 3 0 0 0 4 0 {GEN}", f"NDRAIN2 3 11 0 0 0 13 0 {GEN}",
    ]
    if resume:
        lines.extend(["metrics 7 23 24 10 0 12 0 0 14 19 22 1", "attempt 0",
                      "control 1 1 1 1 1", "stats 1 0 61440 0 0 0 1 0 0 1000 0 1",
                      "NRESUME1 4 25 21 0"])
    else:
        lines.extend(["command 5 17 18 0", "receipt5 24 1", "metrics 7 0 0 10 19 12 0 0 14 19 22 0",
                      "attempt -1", "control 1 0 1 1 0", "stats 0 0 0 0 0 1 0 0 0 0 0 1",
                      f"NDRAIN2 5 20 0 0 0 21 0 {GEN}"])
    return scenario, lines


class TraceTest(unittest.TestCase):
    def validate(self, resume):
        scenario, lines = sample(resume)

        def read(trace):
            return parse("\n".join(trace) + "\n", scenario, GEN, 0, 0)

        self.assertEqual(read(lines)["next"], 1)
        damaged = {
            "duplicate event": lines + [lines[-1]],
            "missing event": lines[:-1],
            "event order": lines[:6] + [lines[-1]] + lines[6:-1],
            "wrong generation": [x.replace(GEN, "2" * 32) if x.startswith("NDRAIN2 3")
                                 else x for x in lines],
            "receipt before ACK": [x.replace(" 14 19 22 ", " 12 19 22 ") for x in lines],
            "duplicate grant": lines + [lines[5]],
            "extra ACK": lines + [lines[7].replace("NDRAIN2 3", "NDRAIN2 7")],
        }
        for reason, trace in damaged.items():
            with self.subTest(reason=reason), self.assertRaises(AssertionError):
                read(trace)

    def test_resume(self):
        self.validate(True)

    def test_second_hold(self):
        self.validate(False)


    def test_controller_receipt_and_read_boundary(self):
        scenario, lines = sample(False)

        def read(trace):
            return parse("\n".join(trace) + "\n", scenario, GEN, 0, 0)

        row = read(lines)
        self.assertTrue(row["same_read"])
        self.assertEqual(row["metrics_ns"]["ack5_received"], 7)
        self.assertEqual(row["metrics_ns"]["ack5_to_receive"], 3)
        for trace in (
            [line for line in lines if not line.startswith("receipt5 ")],
            lines + ["receipt5 24 1"],
            [line.replace("receipt5 24", "receipt5 20") for line in lines],
            [line.replace("receipt5 24 1", "receipt5 24 2") for line in lines],
            [line.replace("14 19 22", "14 16 22") for line in lines],
        ):
            with self.assertRaises(AssertionError):
                read(trace)

    def test_split_reclaim_order(self):
        _, lines = sample(False)
        split = ("\n".join(lines).replace("resume_hold", "resume_split")
                 .replace("receipt5 24 1", "receipt5 24 0")
                 .replace("12 0 0 14 19", "12 20 0 14 16")
                 .replace("control 1 0 1 1", "control 1 0 1 2") + "\nperm 17\n")

        def read(trace):
            return parse(trace, "resume_split", GEN, 0, 0)

        self.assertEqual(reader["group"](read(split)), "separate2")
        for trace in (
            split.replace("perm 17", "perm 18"),
            split.replace("12 20 0", "12 19 0"),
            split.replace("12 20 0", "12 22 0"),
            split.replace("12 20 0", "12 0 0"),
            split.replace("control 1 0 1 2", "control 1 0 1 1"),
        ):
            with self.assertRaises(AssertionError):
                read(trace)

    def test_hold_inside_fill(self):
        _, lines = sample(False)
        trace = ("\n".join(lines).replace("resume_hold", "resume_alloc")
                 .replace("receipt5 24 1", "receipt5 24 0")
                 .replace("12 0 0 14 19", "12 20 0 14 16")
                 .replace("control 1 0 1 1", "control 1 0 1 2") + "\nallocated 16\nperm 21\n")

        def read(text):
            return parse(text, "resume_alloc", GEN, 0, 0)

        metrics = read(trace)["metrics_ns"]
        self.assertEqual((metrics["fill_window"], metrics["send_after_alloc"],
                          metrics["write_to_perm"], metrics["ack5_received"]), (5, 1, 3, 7))
        for bad in (
            trace.replace("allocated 16", ""),
            trace + "allocated 16\n",
            trace.replace("allocated 16", "allocated 18"),
            trace.replace("perm 21", "perm 17"),
            trace.replace("perm 21", "perm 23"),
            trace.replace("receipt5 24", "receipt5 19"),
            trace.replace("receipt5 24 0", "receipt5 24 1"),
        ):
            with self.assertRaises(AssertionError):
                read(bad)

    def test_reclaim_uses_only_matched_observations(self):
        def row(value):
            return {"metrics_ns": {"second_reclaim": value}}

        compare = reader["compare"]
        unmatched = (row(None), row(800))
        self.assertEqual(compare([unmatched]), {})
        self.assertEqual(compare([unmatched, (row(9), row(6))])["second_reclaim"], {
            "baseline": 9, "candidate": 6, "median": -3, "pairs": 1, "candidate_faster": 1,
        })


if __name__ == "__main__":
    unittest.main()
