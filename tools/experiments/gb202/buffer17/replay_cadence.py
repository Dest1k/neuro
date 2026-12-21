"""Replay READY3 definitions with the existing PAIR7 virtual clock and fake processes."""
import importlib.util
from pathlib import Path
import sys
import unittest


def fixture(folder):
    source = Path(__file__).resolve().parents[1] / "local13/pair7/test_metrics.py"
    spec = importlib.util.spec_from_file_location("pair7", source)
    sim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sim)
    # Only the two reviewed READY3 definitions differ from PAIR7.
    for name, digest in (
        ("monitor.py", "006613551ed2bd7065bf0861869fa8b2feb9431d2030c6cafd9ec240fd79c392"),
        ("preflight.py", "55802180318426762a9c52eaf1e65009958cb59b4c4a5f3b843f9a025f89baf0"),
    ):
        sim.PINS[name] = sim.PINS[name][0], digest
    if not sim.run({n: (folder/n).read_bytes() for n in sim.PINS}):
        raise SystemExit(1)
    return sim


class Cadence(unittest.TestCase):
    def observe(self, visible_ms, alive=True):
        case = sim.MetricsTests()
        case.setUp()
        case.alive = alive
        start = case.tick

        def advance(seconds):
            case.tick += round(seconds * sim.NS)

        def children(proc):
            if proc.name == "101":
                return ["102"]
            self.assertEqual(proc.name, "102")
            ms = (case.tick - start) // 1_000_000
            return [pid for onset, pid in [(3000, "103"), (13000, "104")]
                    if onset <= ms < onset + visible_ms]

        case.scope["time"].sleep = advance
        case.scope["children"] = children
        return case, case.snapshot()

    def test_short_events_and_absence_are_indistinguishable(self):
        baseline = None
        for duration, alive in [(0, True), (2, True), (0, False)]:
            with self.subTest(duration=duration, alive=alive):
                case, row = self.observe(duration, alive)
                if baseline is None:
                    baseline = row
                self.assertEqual(row, baseline)
                self.assertEqual(row["events"], [])
                self.assertTrue(row["trusted"] and row["stable"])
                with self.assertRaisesRegex(RuntimeError, "telemetry sample count"):
                    case.scope["_metrics"](row, case.boot)

    def test_same_schedule_longer_visibility(self):
        case, row = self.observe(8)
        self.assertEqual([at - row["begin"][1] for at, _ in row["events"]],
                         [3_003_000_000, 13_006_000_000])
        self.assertEqual(case.scope["_metrics"](row, case.boot), [101, 456, 789])


if __name__ == "__main__":
    sim = fixture(Path(sys.argv[1]))
    unittest.main(argv=[sys.argv[0]])
