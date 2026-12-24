# SPDX-License-Identifier: MIT
"""Compare the B63 and instrumented HOLD checks on synthetic byte strings."""
from copy import deepcopy
import marshal
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import meter326
from tools.experiments.gb202.window238.test_delta291 import extract


PAIR = os.environ.get("WINDOW238_PAIR318")
RANKS = ("0", "1", "2", "3")
ROOT = Path("synthetic")


def validators(source):
    env = dict(marshal=marshal, re=re, SimpleNamespace=SimpleNamespace)
    extract(env, source, "frozen", "extend", "refresh291")
    return SimpleNamespace(**env)


def _progress(raw, resumes):
    return [tuple(map(int, line.split()[1:])) for line in raw.splitlines()]


def _audit(root, report, *, capture=None, through_ns=None):
    # Stand in for the full check. Observe rereads and the requested boundary.
    for key in RANKS:
        raw = _read_output(root / key / "output")
        if capture is not None:
            capture[key] = (raw, report["phases"][-1]["last_ns"], [])
    return through_ns


def _unused(*args):
    raise AssertionError("unexpected audit helper")


# Meter326.view binds all four globals on the supplied audit module.
_commands = _record_bytes = _read_output = _unused
FleetGeometry = SimpleNamespace(from_manifest=lambda report: SimpleNamespace(tiles_per_attempt=4))


def samples(*stamps):
    return b"".join(f"NPROG1 {stamp} 8 0\n".encode() for stamp in stamps)


@unittest.skipUnless(PAIR, "provide WINDOW238_PAIR318 for the pinned worker source")
class Extend326(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (Path(PAIR).parent / "b63/preserved/worker25.py").read_text()
        candidate = meter326.worker(source)  # Verify the original before extracting either version.
        cls.original = validators(source)
        cls.candidate = validators(candidate)

    def setUp(self):
        phase = dict(name="warm_hold", last_ns=20, workers={key: dict(last_tiles=8) for key in RANKS})
        self.report = dict(phases=[phase], devices=list(range(4)), drain_generations=dict.fromkeys(RANKS),
                           deliveries=[])
        self.captured, self.raw, self.reread = {}, {}, {}
        pending = [(), (20,), (20, 40), ()]
        added = [(), (39, 40, 41), (41,), (30,)]
        for key, old, new in zip(RANKS, pending, added, strict=True):
            prefix = samples(10, *old)
            self.captured[key] = (prefix, 10, [(t, 8, 0) for t in old])
            self.raw[key] = prefix + samples(*new)
        self.seal = self.original.frozen(self.report)
        self.assertEqual(self.seal, self.candidate.frozen(self.report))

    def compare(self, *, refresh=True, epoch=2, now=40):
        def invoke(code, tap):
            report, captured = deepcopy((self.report, self.captured))
            reads = []

            def read(path):
                key = path.parent.name
                self.assertEqual(path, ROOT / key / "output")
                raw = self.reread.get(key, self.raw[key]) if key in reads else self.raw[key]
                reads.append(key)
                return raw

            audit = sys.modules[__name__]
            with patch.object(audit, "_read_output", read):
                if tap:
                    tap.start()
                try:
                    args = ROOT, report, now, (self.seal, captured)
                    if refresh:
                        result = (code.refresh291(*args, tap.view(audit), tap) if tap
                                  else code.refresh291(*args, audit))
                    else:
                        result = code.extend(*args, audit)
                except ValueError as exc:
                    result = str(exc)
                finally:
                    if tap:
                        tap.mark(-1)
            self.assertEqual(captured, self.captured)
            return result, report, tuple(reads)

        tap = meter326.Meter326(epoch) if refresh else None
        expected = invoke(self.original, None)
        actual = invoke(self.candidate, tap)
        self.assertEqual(actual, expected)
        calls = {}
        if tap:
            events = tuple(map(tuple, tap.spans[0]))
            calls = {tag: n for tag, n, _, _ in meter326.selftime(events)}
            self.assertEqual(calls.get(3, 0), len(actual[2]))
        return (*actual, tap, calls)

    def test_fast_counts_pending_and_new_before_the_open_boundary(self):
        for epoch in (1, 2):
            with self.subTest(epoch=epoch):
                fast, report, reads, tap, calls = self.compare(epoch=epoch)
                self.assertIs(fast, True)
                self.assertEqual(report["phases"][-1]["last_ns"], 40)
                self.assertEqual(reads, RANKS)
                self.assertEqual([event[0] for event in tap.spans[0]], meter326.STILL)
                self.assertEqual(calls, {1: 1, 3: 4, 5: 4, 6: 2, 7: 8, 8: 1})
                self.assertEqual(tap.rows, [[epoch, 0, 14, 14, 0, 0, 0],
                                            [epoch, 1, 28, 70, 1, 3, 2],
                                            [epoch, 2, 42, 56, 2, 1, 1],
                                            [epoch, 3, 14, 28, 0, 1, 1]])

    def test_full_fallback_for_changed_seal_or_tail(self):
        for changed in ("seal", "tail"):
            with self.subTest(changed=changed):
                self.report["deliveries"] = [1] if changed == "seal" else []
                if changed == "tail":
                    self.raw["0"] += b"OTHER\n"
                fast, report, reads, tap, calls = self.compare()
                self.assertIs(fast, False)
                self.assertEqual(report["phases"][-1]["last_ns"], 40)
                self.assertEqual(reads, RANKS * 2)
                self.assertEqual(tap.rows, [])
                self.assertEqual(calls, {1: 1, 3: 8, 6: 1, 7: 4, 9: 1})

    def test_rewritten_prefix_even_when_first_rank_needs_fallback(self):
        self.raw["3"] = b"!" + self.raw["3"][1:]
        for extra in (b"", b"OTHER\n"):
            with self.subTest(extra=extra):
                self.raw["0"] += extra
                error, report, reads, tap, calls = self.compare()
                self.assertEqual(error, "rewritten body evidence")
                self.assertEqual(report, self.report)
                self.assertEqual(reads, RANKS)
                self.assertEqual(tap.rows, [])
                self.assertNotIn(9, calls)

    def test_prefix_rechecked_after_fallback(self):
        self.raw["1"] += b"OTHER\n"
        self.reread["1"] = self.raw["1"].replace(b"OTHER", b"ALTER")
        error, _, reads, tap, calls = self.compare()
        self.assertEqual(error, "rewritten replay evidence")
        self.assertEqual(reads, RANKS * 2)
        self.assertEqual(calls[9], 1)
        self.assertEqual(tap.rows, [])

    def test_rejected_extension_does_not_count_failed_rank(self):
        self.raw["0"] += b"NPROG1 30 12 0\n"
        error, report, reads, tap, calls = self.compare()
        self.assertEqual(error, "invalid HOLD extension")
        self.assertEqual(report, self.report)
        self.assertEqual(reads, RANKS)
        self.assertEqual(calls[8], 1)
        self.assertEqual(tap.rows, [])

    def test_coverage_limit_uses_last_included_sample(self):
        # Rank 0 has no later samples. All other ranks cover a longer interval.
        fast, _, _, tap, _ = self.compare(now=200_000_010)
        self.assertIs(fast, True)
        self.assertEqual([r[-1] for r in tap.rows], [0, 4, 3, 1])
        error, report, _, tap, _ = self.compare(now=200_000_011)
        self.assertEqual(error, "missing HOLD coverage")
        self.assertEqual(report, self.report)
        self.assertEqual(tap.rows, [])

    def test_resume_extend_without_tap(self):
        self.report.update(fresh_begin_ns=35, fresh_end_ns=38)
        result, report, reads, _, _ = self.compare(refresh=False)
        self.assertIsNone(result)
        self.assertEqual(report, self.report)
        self.assertEqual(reads, RANKS)
        self.raw["0"] += b"OTHER\n"
        result, _, reads, _, _ = self.compare(refresh=False)
        self.assertEqual(result, 40)  # The full check received through_ns.
        self.assertEqual(reads, ("0", *RANKS))
        self.raw["0"] = b"changed\n"
        result, _, reads, _, _ = self.compare(refresh=False)
        self.assertEqual(result, "rewritten HOLD evidence")
        self.assertEqual(reads, ("0",))


if __name__ == "__main__":
    unittest.main()
