"""Physical row assignment on CPU fixtures. No device or process access."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rank_samples import bind_ranks, observe_ranks, retire_ranks


class Worker:
    def __init__(self, trial, barrier, until, check):
        self.trial = trial
        self.state = dict(observed=0, absent=False, retire_ns=None)

    def observe(self, pid, card, at):
        if pid != self.trial.pid:
            raise RuntimeError("compute owner")
        self.state["observed"] += 1
        self.sample = (card, at)


class RankSamples(unittest.TestCase):
    inference = (100, 101, 102, 103)
    stock = 20

    def bindings(self, n):
        return {str(i): (SimpleNamespace(parent=SimpleNamespace(pid=200+i),
                                         pid=300+i), object(), None) for i in range(n)}

    def cards(self, pids):
        rows = []
        for i, inference in enumerate(self.inference):
            owners = (inference,)
            if i < len(pids):
                owners = (pids[i], inference) if i % 2 else (inference, pids[i])
            rows.append((5000+i, 60+i, 0, owners, 200000, 70))
        return rows

    def test_bind_observe_retire(self):
        for n in (1, 2, 4):
            b = self.bindings(n)
            workers = bind_ranks(tuple(b), b, Worker, 900)
            cards = self.cards(range(300, 300+n))
            for tick in (101, 102):
                observe_ranks(workers, cards, self.inference, self.stock, tick)
                self.assertEqual([w.sample for w in workers], [(c, tick) for c in cards[:n]])
            workers[-1].state["absent"] = True
            with self.assertRaises(RuntimeError):
                retire_ranks(workers, 103)
            self.assertTrue(all(w.state["retire_ns"] is None for w in workers))
            workers[-1].state["absent"] = False
            retire_ranks(workers, 104)
            self.assertEqual([w.state["retire_ns"] for w in workers], [104]*n)
            with self.assertRaises(RuntimeError):
                retire_ranks(workers, 105)

    def test_bad_rows(self):
        for pids, gpu in [([300, 300], 1), ([300, self.stock], 1),
                          ([300, 301, 302], 2), ([300, 100], 1),
                          ([300, 101], 1), ([300, 200], 1), ([301, 300], 0)]:
            b = self.bindings(2)
            workers = bind_ranks(tuple(b), b, Worker, 900)
            with self.subTest(pids=pids), self.assertRaises(RuntimeError) as caught:
                observe_ranks(workers, self.cards(pids), self.inference, self.stock, 101)
            self.assertEqual(caught.exception.details["gpu"], gpu)
        with self.assertRaises(RuntimeError):
            observe_ranks(workers, self.cards([300, 301])[:3], self.inference, self.stock, 102)

    def test_bad_bindings(self):
        for n in (0, 3):
            b = self.bindings(n)
            with self.assertRaises(ValueError):
                bind_ranks(tuple(b), b, Worker, 900)
        for part in (0, 1):
            b = self.bindings(2)
            with self.assertRaises(ValueError):
                bind_ranks(("0", "1"), {"0": b["0"]}, Worker, 900)
            b["1"] = tuple(b["0"][i] if i == part else v for i, v in enumerate(b["1"]))
            with self.assertRaises(ValueError):
                bind_ranks(tuple(b), b, Worker, 900)


if __name__ == "__main__":
    unittest.main()
