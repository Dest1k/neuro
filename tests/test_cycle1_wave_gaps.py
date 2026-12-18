"""Synthetic timestamps on a single clock. No live traffic."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from cycle1_wave_gaps import cycle1, gaps


def wave(clients):
    # The input order deliberately differs from the time order.
    return dict(a=min(c[0] for c in clients)*1_000_000, z=max(c[2] for c in clients)*1_000_000,
                counts=dict(request_success_total=len(clients), num_preemptions_total=0),
                accept=sorted([[a*1_000_000, 0] for _, a, _ in clients]),
                rows=[dict(ok=True, http_status=200, t0_ns=t*1_000_000, done_ns=d*1_000_000,
                           content_first_ns=(a+1)*1_000_000) for t, a, d in clients])


def run(*waves):
    return dict(error=None, admission=[e for w in waves for e in w["accept"]], waves=waves)


class TestGaps(unittest.TestCase):
    def setUp(self):
        self.data = run(wave([(2, 4, 100), (1, 3, 80)]), wave([(325, 329, 401), (320, 330, 400)]),
                        wave([(611, 613, 690)]))

    def test_wave_extrema(self):
        entry, = gaps(self.data, [120, 120])
        self.assertEqual(entry["count"], 2)
        self.assertEqual(entry["to_client_ms"], dict(min=210, median=215, max=220, total=430))
        self.assertEqual(entry["to_accept_ms"], dict(min=212, median=220.5, max=229, total=441))

    def test_separate_delays(self):
        a, b = gaps(self.data, [17000, 120])
        self.assertEqual((a["delay_ms"], a["to_client_ms"]["median"]), (120, 210))
        self.assertEqual((b["delay_ms"], b["to_client_ms"]["median"]), (17000, 220))

    def test_wrong_order_or_count(self):
        with self.assertRaises(ValueError):
            gaps(self.data, [120])
        with self.assertRaises(ValueError):
            cycle1(dict(waves=[dict(label="short1r0-warm")]), self.data)

    def test_incomplete_or_inconsistent(self):
        for path, replacement in (
            (("error",), "gap"), (("admission",), []), (("waves", 1, "a"), 90_000_000),
            (("waves", 1, "rows", 0, "http_status"), 500),
            (("waves", 1, "rows", 0, "done_ns"), None),
            (("waves", 0, "counts", "num_preemptions_total"), 1),
            (("waves", 0, "accept", 0, 0), 0),
        ):
            with self.subTest(path=path):
                data = self.data
                for part in path[:-1]:
                    data = data[part]
                original = data[path[-1]]
                data[path[-1]] = replacement
                with self.assertRaises(ValueError):
                    gaps(self.data, [120, 120])
                data[path[-1]] = original


if __name__ == "__main__":
    unittest.main()
