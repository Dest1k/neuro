"""Replay ACCEPT12 offsets against eligible_front using only synthetic rows."""
import ast
from pathlib import Path
import runpy
import sys
import traceback
import unittest


FIX = runpy.run_path(str(Path(__file__).resolve().parent.parent / "pair8_front" / "test_eligible.py"))
TIMES_NS = (238417745, 495661354, 750051649, 1004559354, 1258017580,
            1510093549, 1762428401, 2014009699)
DEADLINE = "0 <= elapsed < 2*NS"
LAST = "index < 7 and 0 <= now()-go < 2*NS-80_000_000"


class LimitTest(unittest.TestCase):
    def exercise(self, end, row, expected, pending="RECEIVED"):
        ticks = TIMES_NS[:-1] + (end,)
        obs = FIX["Observation"]()
        waits = []

        def snapshot():
            tick = ticks[obs.reads]
            self.assertLess(obs.clock, FIX["GO"] + tick)
            obs.clock = FIX["GO"] + tick
            obs.reads += 1
            return FIX["view"](FIX[row if obs.reads == 8 else pending])

        def watch(ms):
            waits.append(ms)
            obs.clock += ms * 1_000_000
            return []

        obs.watch = watch
        env = dict(re=FIX["re"], IPv4Address=FIX["IPv4Address"], address=FIX["VIP"],
                   PROXY=FIX["PID"], NS=FIX["NS"], now=lambda: obs.clock,
                   raw_front=snapshot, require_active=obs.active)
        exec(program, env)
        if expected is None:
            self.assertEqual(env["eligible_front"](obs, 17, FIX["GO"]), FIX["PEERS"])
        else:
            try:
                env["eligible_front"](obs, 17, FIX["GO"])
            except ValueError as exc:
                line, = (n for frame, n in traceback.walk_tb(exc.__traceback__)
                         if frame.f_code.co_name == "eligible_front")
                self.assertEqual(lines[line - 1].strip(), "_need(" + expected + ")")
                self.assertEqual(exc.front_history,
                                 [[t, 1, int(i < 7 or row != "OK")] for i, t in enumerate(ticks)])
            else:
                self.fail("unexpected admission")
        self.assertEqual(obs.reads, 8)
        self.assertEqual(waits, [0, 0, 80] * 7 + ([0] if expected == DEADLINE else [0, 0]))

    def test_recorded_pending_offsets(self):
        for kind in ("NEW", "RECEIVED"):
            with self.subTest(kind=kind):
                self.exercise(TIMES_NS[-1], kind, DEADLINE, kind)

    def test_fifteen_ms_earlier_still_pending(self):
        self.exercise(TIMES_NS[-1] - 15_000_000, "RECEIVED", LAST)

    def test_fifteen_ms_earlier_complete(self):
        self.exercise(TIMES_NS[-1] - 15_000_000, "OK", None)

    def test_complete_at_limit(self):
        self.exercise(2_000_000_000, "OK", DEADLINE)

    def test_complete_just_inside_limit(self):
        self.exercise(1_999_999_999, "OK", None)


if __name__ == "__main__":
    path = Path(sys.argv.pop(1))
    program = FIX["extract"](path)
    lines = ast.literal_eval(ast.parse(path.read_bytes()).body[1].value).splitlines()
    unittest.main()
