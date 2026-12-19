"""Offline regression checks for the PREPRESUME1 trace reader."""
from pathlib import Path
import runpy
import unittest


parse = runpy.run_path(str(Path(__file__).with_name("prepresume.py")))["parse"]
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
        lines.extend(["command 5 17 18 0", "metrics 7 0 0 10 19 12 0 0 14 19 22 0",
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


if __name__ == "__main__":
    unittest.main()
