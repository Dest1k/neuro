# SPDX-License-Identifier: MIT
"""Counterfactual waits on B57 prefixes. No operator entry points or devices."""
import hashlib
import json
import os
from pathlib import Path
import unittest

from tools.experiments.gb202.window238 import progress299
from tools.experiments.gb202.window238.test_advance290 import parser, pinned


B57 = os.environ.get("WINDOW238_B57")
REPORT = "aee39daf20f8e88154df601cab93d9c4999ea0c290ba928e0657dfa277a02d78"
CANDIDATE = "f6e3f3df3458bbec77e050af4e99d25555d72590e94df715a2c6acd4f75f2e2c"
RANKS = ("0", "1", "2", "3")


def original(outputs, edge, prior, progress, read):
    return all(sum(t >= edge for t, _, _ in progress(read(path), {})) >= 2
               for path in outputs)


def run(predicate, parse, edge, rounds):
    calls, sizes, verdicts, prior = [], [], [], {}

    def read(key):
        calls.append(key)
        return raw[key]

    def progress(data, resumes):
        sizes.append(len(data))
        return parse(data)

    for raw in rounds:
        verdicts.append(predicate(RANKS, edge, prior, progress, read))
        if verdicts[-1]:
            break
    return verdicts, calls, sum(sizes)


def cuts(root):
    report = json.loads(pinned(root / "result.json", REPORT))
    hold, = (p for p in report["phases"] if p["name"] == "warm_hold")
    for ph in hold, report["second"]:
        edge = max(r["ack_ns"] for r in ph["reads"].values())
        one, two = {}, {}
        for rank in RANKS:
            raw = pinned(root / rank / "output", report["output_sha256"][rank])
            offset = ph["reads"][rank]["end_offset"]
            if raw[offset-1:offset] != b"\n":
                raise ValueError("unclosed ACK")
            for line in raw[offset:].splitlines(keepends=True):
                offset += len(line)
                if line.startswith(b"NPROG1 ") and int(line.split()[1]) >= edge:
                    if rank in one:
                        two[rank] = raw[:offset]
                        break
                    one[rank] = raw[:offset]
        # The first failed visit reads only rank zero. In the second,
        # either rank zero or rank two lacks a second sample.
        yield edge, one, two


class Poll(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parse = staticmethod(parser(Path(__file__).resolve().parents[3]))

    def test_partial_tail_and_short_circuit(self):
        one = dict.fromkeys(RANKS, b"NPROG1 10 5 1\r\n")
        ready = one["0"] + b"NPROG1 12 6 1"
        two = dict.fromkeys(RANKS, ready + b"000\n")
        rounds = [dict(one, **{"0": ready}), two]
        a = run(original, self.parse, 10, rounds)
        b = run(progress299.progress299, self.parse, 10, rounds)
        self.assertEqual(a[:2], ([False, True], ["0", "1", *RANKS]))
        self.assertEqual(b[:2], a[:2])
        self.assertEqual(a[2] - b[2], len(one["1"]))

    def test_ready_rank_rechecked(self):
        raw = b"NPROG1 10 5 0\nNPROG1 11 6 0\n"
        first = dict.fromkeys(RANKS, raw)
        first["1"] = b""
        for tail in (b"NPROG1 11 7 0\n", b"NPROG1 12 5 0\n", b"NPROG1 12 6 bad\n"):
            for fn in original, progress299.progress299:
                with self.assertRaises(ValueError):
                    run(fn, self.parse, 10, [first, dict.fromkeys(RANKS, raw + tail)])
        for changed in (raw[:-1], raw.replace(b" 5 ", b" 4 ")):
            with self.assertRaises(ValueError):
                run(progress299.progress299, self.parse, 10, [first, dict.fromkeys(RANKS, changed)])

    def test_empty_duplicate_or_missing_ranks(self):
        for keys in ((), RANKS[:-1], RANKS + ("4",), ("0", "0", "2", "3")):
            with self.assertRaises(ValueError):
                progress299.progress299(keys, 0, {}, None, None)

    @unittest.skipUnless(B57, "requires local B57 release and archive")
    def test_worker(self):
        source = (Path(B57) / "release" / "worker25.py").read_text()
        with self.assertRaises(ValueError):
            progress299.worker(source + "\n")
        worker = progress299.worker(source)
        self.assertEqual(hashlib.sha256(worker.encode()).hexdigest(), CANDIDATE)
        self.assertEqual(worker[worker.index("            t7 = clock()\n            need(self.once291"):],
                         source[source.index("            t7 = clock()\n            need(self.once291"):])
        for token in ("self._ready()", "self.bridge.current(", "time.sleep(.005)", "ready_ns +="):
            self.assertGreater(source.count(token), 0)
            self.assertEqual(source.count(token), worker.count(token))

    @unittest.skipUnless(B57, "requires local B57 release and archive")
    def test_two_epochs(self):
        root = Path(B57) / "worker-preserved"
        parse = parser(root / "worker25")
        for edge, one, two in cuts(root):
            for count in range(4):
                mid = dict(one)
                for key in RANKS[:count]:
                    mid[key] = two[key]
                rounds = (one, mid, two)
                a = run(original, parse, edge, rounds)
                b = run(progress299.progress299, parse, edge, rounds)
                self.assertEqual(a[:2], ([False, False, True], ["0", *RANKS[:count+1], *RANKS]))
                self.assertEqual(b[:2], a[:2])
                self.assertEqual(b[2], sum(map(len, two.values())))
                self.assertLess(b[2], a[2])


if __name__ == "__main__":
    unittest.main()
