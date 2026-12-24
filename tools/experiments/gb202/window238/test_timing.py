# SPDX-License-Identifier: MIT
import ast
from dataclasses import replace
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import observer, session, timing
GB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(GB / "live19"), str(GB / "isolate64")]
from phases import Phases
from test_phases import Feed, PID, GEN
from timer_horizon import diagnosis

NS = 10**9
BASE = timing.Timing(prepare_s=90, drain_s=55, switch_s=2, load_s=0, compile_s=0,
                     warmup_s=80, trial_s=20, rollback_s=30, stock_s=75, verify_s=27)
LONG = replace(BASE, load_s=390, compile_s=190, warmup_s=120, rollback_s=460)
ARCHIVE = os.getenv("WINDOW238_ARCHIVE")


class Schedule(unittest.TestCase):
    def test_components_and_reserve(self):
        for t in (BASE, LONG, replace(LONG, trial_s=88000)):
            s = t.stages
            self.assertEqual(list(s.values()), sorted(s.values()))
            self.assertEqual(s["stop"], t.drain_s + s["ready"] + 9)
            self.assertGreater(t.lease_s - 4, t.alarm_s + 1.25 + t.rollback_s)
            self.assertGreater(t.reserve_ns, (t.rollback_s+t.stock_s+t.verify_s)*NS)
            self.assertEqual(t.lease_s, t.total_s)
            self.assertEqual(t.report_s + 25, t.observe_s)
            self.assertEqual(t.issue_s - t.prepare_s, t.total_s)
            self.assertEqual(t.calendar_s, t.total_s + 10)
            self.assertGreater(t.timeout_s, t.total_s)
        for key in ("drain_s", "switch_s", "compile_s", "trial_s", "load_s", "warmup_s"):
            more = replace(BASE, **{key: getattr(BASE, key) + 77})
            self.assertEqual(more.total_s, BASE.total_s + 77)
            self.assertEqual(more.reserve_ns, BASE.reserve_ns)
        for key in ("rollback_s", "stock_s", "verify_s"):
            more = replace(BASE, **{key: getattr(BASE, key) + 77})
            self.assertEqual(more.alarm_s, BASE.alarm_s)
            self.assertEqual(more.reserve_ns, BASE.reserve_ns + 77 * NS)

    def test_no_floor_or_ceiling_at_legacy_limit(self):
        for total in (299, 300, 301, 3700):
            t = replace(BASE, warmup_s=1, trial_s=1, stock_s=30)
            t = replace(t, trial_s=t.trial_s + total - t.total_s)
            self.assertEqual(t.total_s, total)

    def test_invalid(self):
        for field in BASE.__dict__:
            for val in (True, 1.5, -1):
                with self.assertRaises(ValueError):
                    replace(BASE, **{field: val})
        for d in (dict(prepare_s=16), dict(drain_s=10), dict(rollback_s=0),
                  dict(verify_s=0), dict(stock_s=0), dict(compile_s=10**10)):
            with self.assertRaises(ValueError):
                replace(BASE, **d)
        with self.assertRaises(ValueError):
            timing.adapt({}, BASE)

    def test_same_timer_type_in_live_observer(self):
        p = LONG.plan(operation="example", generation=3, cut_ns=1_500_000)
        due = p.start_ns + LONG.alarm_s * NS
        armed = p.arm(operation="example", generation=3, requested_due_ns=due,
                      timer_due_ns=due, confirmed_ns=1, independent=True)
        feed = Feed()
        trace = Phases(PID, GEN, feed, window=armed)
        feed.row.update(interval=list(p.lease), revision=3)
        self.assertEqual(trace.step(lease=p.lease), "idle")
        boundary = 2 + (LONG.prepare_s + LONG.calendar_s) * 10**6
        items = [dict(unit="apt-daily.timer", next=boundary),
                 dict(unit="fwupd-refresh.timer", next=boundary+1)]
        hit, = diagnosis(items, 2, plan=p, preparation_us=LONG.prepare_s*10**6)
        self.assertEqual(hit["margin_us"], 0)

    def test_readback_before_cut_and_extension(self):
        origin = 100000 * NS
        cut = origin + 2 * NS
        key = dict(operation="synthetic", generation=3)
        p = BASE.plan(cut_ns=cut, **key)
        due = origin + BASE.alarm_s * NS + 1_250_000_000
        old = p.arm(**key, requested_due_ns=due, timer_due_ns=due,
                    confirmed_ns=cut - 1, independent=True)
        other = LONG.plan(cut_ns=cut, **key)
        new_due = origin + LONG.alarm_s * NS
        args = dict(**key, requested_due_ns=new_due, timer_due_ns=new_due,
                    confirmed_ns=due-1, independent=True)
        for fail in (dict(confirmed_ns=due), dict(timer_due_ns=due),
                     dict(independent=False), dict(generation=4)):
            with self.assertRaises(ValueError):
                old.extend(other, **(args | fail))
        self.assertEqual(old.timer_due_ns, due)
        after = old.extend(other, **args)
        self.assertIs(after.previous, old)
        self.assertEqual(after.plan.reserve_ns, LONG.reserve_ns)


@unittest.skipUnless(ARCHIVE, "provide local A42/B48 archives")
class Pinned(unittest.TestCase):
    def inputs(self, case):
        root = Path(ARCHIVE) / case
        keys = [*observer._SOURCES, *timing.PINS, "release/job.py"]
        return {key: (root / key).read_text() for key in keys}

    def test_guests(self):
        for case in ("a42", "b48"):
            inputs = self.inputs(case)
            for t in (BASE, LONG, replace(LONG, drain_s=86400)):
                texts = timing.adapt(observer.adapt(inputs, t), t)
                code = texts["release/job.py"]
                self.assertNotEqual(inputs["release/job.py"], code)
                vals = {n.targets[0].id: ast.literal_eval(n.value)
                        for n in ast.parse(code).body
                        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                        and n.targets[0].id in ("MARK58", "EARLY58")}
                self.assertEqual(vals, dict(MARK58=t.lease_s, EARLY58=t.stages))
                self.assertIn(f"stamp<=now+{t.calendar_s*10**6}", code)
                self.assertIn(f"ttl_ms={t.lease_s*1000}", code)
                self.assertIn("watchdog()", code)
                self.assertIn("0<cut-dispatched238<10*NS", code)
                self.assertIn("p.poll(min(2147483647,", code)
                self.assertNotIn("[1-9][0-9]{0,2}',delay", code)
                self.assertIn("len(delay)<=len(str(MARK58))", code)
                self.assertIn("active(watch+'.timer')", code)
                for name in timing.PINS:
                    self.assertIn(str(t.lease_s * NS), texts[name])
                self.assertIn(str(t.drain_s * NS), texts["release/phases.py"])
                self.assertIn(f"limit=stamp+{t.observe_s}*", texts["release/steps.inc"])
                self.assertIn(f"<{t.total_s}*NS", texts["controller.py"])

    def test_unknown_and_short_worker_fail(self):
        files = self.inputs("b48")
        for key in (*timing.PINS, "release/job.py"):
            with self.assertRaises(ValueError):
                timing.adapt(files | {key: files[key] + "\n"}, LONG)
        with self.assertRaises(ValueError):
            timing.adapt(files, replace(BASE, warmup_s=1))

    @unittest.skipUnless(all(os.getenv("WINDOW238_" + key)
                             for key in ("SESSION", "OPERATOR", "RETIRE")), "pinned session")
    def test_session_and_cleanup(self):
        src, operator, retire = (Path(os.environ["WINDOW238_" + key]).read_text()
                                 for key in ("SESSION", "OPERATOR", "RETIRE"))
        for t in (BASE, LONG):
            adapted = session.adapt(src, operator, t, retire=retire)
            self.assertIn(str(t.total_s * NS), session.adapt_retire(retire, t))
            session.check(adapted, operator, t, retire=retire)
