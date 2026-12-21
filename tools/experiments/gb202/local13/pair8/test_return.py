"""CPU-only recovery checks with a simulated clock and no model or network."""
from pathlib import Path
import runpy
import signal
import unittest

check = runpy.run_path(str(Path(__file__).with_name("return_check.py")))["verify_reopened"]
NS = 10**9
ISSUE = "bc55-" + "a"*24


class Recovery(unittest.TestCase):
    def setUp(self):
        self.start = 100*NS
        self.t = self.start + 20*NS
        self.opened = self.t
        self.calls = 0
        self.journal = {}
        self.old = signal.getsignal(signal.SIGALRM)
        self.env = dict(clock=lambda: self.t, measure=self.measure, record=self.record,
                        sleep=self.advance, stock=lambda: True, verify=self.verify)

    def tearDown(self):
        self.assertEqual(self.old, signal.getsignal(signal.SIGALRM))
        self.assertFalse(any(signal.getitimer(signal.ITIMER_REAL)))
        self.assertLessEqual(self.calls, 1)

    def record(self, name, obj):
        if name in self.journal:
            raise FileExistsError(name)
        self.journal[name] = obj

    def advance(self, seconds):
        self.t += round(seconds*NS)

    def measure(self):
        self.assertIn("return-smoke-intent", self.journal)
        self.calls += 1
        self.advance(4)
        return "ok"

    def verify(self, row):
        self.assertEqual(row, "ok")

    def reject(self, error, calls):
        with self.assertRaises(error):
            check(ISSUE, self.start, self.env)
        self.assertEqual(self.calls, calls)
        self.assertNotIn("verified", self.journal)
        if error is TimeoutError:
            self.assertFalse(self.journal["return-unconfirmed"]["ok"])
        if calls:
            with self.assertRaises((FileExistsError, TimeoutError)):
                check(ISSUE, self.start, self.env)

    def test_return_without_trial_or_hold(self):
        states = iter([False, True, False, False, True])
        self.env["stock"] = lambda: next(states)
        result = check(ISSUE, self.start, self.env)
        self.assertEqual(result, dict(ok=True, at=self.t, opened=self.opened,
                                      elapsed_ns=self.t-self.start, stock=True, smoke=True))
        self.assertEqual(self.t, self.opened+5_950_000_000)
        self.assertEqual(list(self.journal)[-1], "verified")
        self.assertEqual(self.calls, 1)
        with self.assertRaises(FileExistsError):
            check(ISSUE, self.start, self.env)

    def test_cut_limit(self):
        self.t = self.start + 240*NS
        self.reject(TimeoutError, 0)

    def test_open_limit(self):
        self.env["stock"] = lambda: False
        self.reject(TimeoutError, 0)
        self.assertEqual(self.t, self.opened + 130*NS)

    def test_slow_intent(self):
        def delayed(name, obj):
            self.record(name, obj)
            if name == "return-smoke-intent":
                self.advance(130)
        self.env["record"] = delayed
        self.reject(TimeoutError, 0)

    def test_lost_response(self):
        def lost():
            self.measure()
            raise ConnectionError
        self.env["measure"] = lost
        self.reject(ConnectionError, 1)

    def test_bad_reply(self):
        self.env["verify"] = lambda _: False
        self.reject(RuntimeError, 1)

    def test_unknown_stock(self):
        self.env["stock"] = lambda: None
        self.reject(RuntimeError, 0)

    def test_reversed_clock(self):
        self.env["stock"] = lambda: self.advance(-1) or True
        self.reject(RuntimeError, 0)

    def test_post_smoke_pending(self):
        self.env["stock"] = lambda: not self.calls
        self.reject(TimeoutError, 1)
        self.assertEqual(self.t, self.opened + 175*NS)

    def test_total_limit(self):
        self.t = self.start + 230*NS
        self.env["stock"] = lambda: not self.calls
        self.reject(TimeoutError, 1)
        self.assertEqual(self.t, self.start + 285*NS)

    def test_alarm(self):
        def hung():
            self.measure()
            signal.getsignal(signal.SIGALRM)(signal.SIGALRM, None)
        self.env["measure"] = hung
        self.reject(TimeoutError, 1)

    def test_broken_journal(self):
        def failed(name, obj):
            if name == "return-smoke-ok":
                raise OSError
            self.record(name, obj)
        self.env["record"] = failed
        self.reject(OSError, 1)


if __name__ == "__main__":
    unittest.main()
