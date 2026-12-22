"""Small synthetic cases for the same classifier embedded in both return paths."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stock_return import stock_layout, stock_result, stock_state


class StockReturn(unittest.TestCase):
    def setUp(self):
        self.ranks = (10, 11, 12, 13)
        self.tp = [[i, p, i] for i, p in enumerate(self.ranks)]
        self.stock = [[i, 42, 4] for i in range(4)]
        self.s = dict(active=[1], queued=[], unknown=[], benchmark_hold=False,
                      model_hold=False, miner_resume_hold=False, inhibit=False,
                      gpu_unknown=False, stop_failed=False, miner_error=None,
                      miner_retry_attempt=0, mining_enabled=True, power_commissioned=True,
                      miner_running=True, engine_state="ready", runtime_generation=5,
                      srb_state="paused", miner_paused=True, miner_pause_mode="freeze")

    def test_exact_layout(self):
        def layout(rows):
            return stock_layout(rows, self.ranks, 42)
        self.assertEqual(layout(self.tp), 0)
        self.assertEqual(layout(self.stock + self.tp), 4)
        for rows in (self.tp[1:], self.tp + self.stock[:2], self.tp * 2,
                     self.tp + [[1, 23, -1]], self.stock + self.tp + self.stock):
            self.assertIsNone(layout(rows))
        self.assertIsNone(stock_layout(self.tp, self.ranks, 10))

    def test_freeze_is_not_compute(self):
        state = stock_state(self.s, 5)
        for n in (0, 4):
            self.assertEqual(stock_result(state, 1, n), "delegated")
            self.assertIsNone(stock_result(state, 0, n))
        for bad in (None, 1, 2, 3, 5, False, 4.0):
            self.assertIsNone(stock_result(state, 1, bad))
        for change in (dict(active=[]), dict(miner_running=False), dict(srb_state="running"),
                       dict(unknown=[1]), dict(stop_failed=True), dict(benchmark_hold=True),
                       dict(runtime_generation=4), dict(miner_error="failed"), dict(gpu_unknown=True)):
            self.assertIsNone(stock_state(dict(self.s, **change), 5))

    def test_quiet_and_hot(self):
        hot = stock_state(dict(self.s, miner_pause_mode="hot"), 5)
        self.assertEqual(stock_result(hot, 0, 4), "hot")
        self.assertIsNone(stock_result(hot, 1, 4))
        for label in ("paused", "running"):
            mode = stock_state(dict(self.s, srb_state=label, active=[],
                                    miner_paused=False, miner_pause_mode=None), 5)
            self.assertEqual(stock_result(mode, 0, 4), "idle")
            self.assertIsNone(stock_result(mode, 0, 0))
            self.assertIsNone(stock_result(mode, False, 4))


if __name__ == "__main__":
    unittest.main()
