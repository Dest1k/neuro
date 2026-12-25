"""An inert owner port. No service access and no production credentials."""
from dataclasses import replace
from types import SimpleNamespace
from threading import Event
import unittest
from unittest.mock import patch

from . import stock
from .stock import Binding, SECOND, boot, run


class Owner:
    def __init__(self, kit):
        self.kit, self.events = kit, []
        self.withdrawn = Event()
        self.row = dict(pid=19, generation="e"*32, revision=2, interval=None, unknown=1,
                        admitted=11, completed=10, pending=0, active=0, refused=1)
        self.closed = self.held = self.spent = False
        self.marker_installed = False
        self.quiet_count = self.returns = 0
        self.binding = Binding("calibration", kit.native_sha, kit.devices, kit.inference,
                               (19, "e"*32, 2), (boot()-1, 1),
                               boot()+192*SECOND, boot()+406*SECOND)
        self.failure = None

    def read(self):
        begin = boot()
        return dict(self.row, at=boot()), begin, boot()

    def claim(self, b):
        if self.spent or self.binding != b:
            return False
        self.spent = True
        self.events.append("claim")
        return True

    def guard_ready(self, b):
        self.events.append("guard")
        return self.failure != "guard"

    def isolate(self, b):
        self.events.append("isolate")
        if self.failure == "before_marker":
            raise RuntimeError("interrupted isolation")
        self.closed = True
        self.marker_installed = True
        self.row.update(revision=3, interval=[boot(), b.expires])
        if self.failure == "after_marker":
            raise RuntimeError("interrupted isolation")
        if self.failure == "arrival":
            self.row.update(admitted=12, active=1)
        return tuple(self.row["interval"])

    def covered(self, b):
        return self.closed and self.failure != "route"

    def quiet(self, b, *, held):
        self.quiet_count += 1
        return self.held is held and (self.failure != "demand" or self.quiet_count != 3)

    def metrics(self, b):
        row = dict(num_requests_running=0, num_requests_waiting=0,
                   num_preemptions_total=0, prompt_tokens_total=10, generation_tokens_total=5)
        if self.failure == "busy":
            row["num_requests_running"] = 1
        if self.failure == "missing":
            row.pop("generation_tokens_total")
        if self.failure == "swapped":
            row["num_requests_swapped"] = 1
        if self.failure == "swapped_zero":
            row["num_requests_swapped"] = 0
        if self.failure == "prior_preemption":
            row["num_preemptions_total"] = 7
        if self.failure == "new_tokens" and self.quiet_count >= 3:
            row["generation_tokens_total"] += 1
        if self.failure == "new_preemptions" and self.quiet_count >= 3:
            row["num_preemptions_total"] += 1
        return "".join(f'vllm:{k}{{engine="0",model_name="sample"}} {v}.0\n'
                       for k, v in row.items())

    def protected(self, b):
        return self.covered(b) and self.kit.check()

    def hold_stock(self, b):
        self.events.append("hold")
        self.held = True
        return self.failure not in ("hold", "double")

    def record(self, name, *values):
        self.events.append(name)
        self.data = values
        return self.failure != name

    def finish(self, b):
        self.events.append("finish")
        if any(w.proc and w.proc.poll() is None for f in getattr(self.kit, "fleets", ()) for w in f.writers):
            raise RuntimeError("unreaped private process")
        self.returns += 1
        if self.closed:
            self.row.update(interval=None, revision=4)
        self.held = self.closed = False
        return self.failure not in ("finish", "double")

    def restored(self, b):
        self.events.append("restored")
        before, _, _ = self.read()
        if self.failure != "no_get":
            for k in ("completed", "admitted"):
                self.row[k] += 2
        return stock.Returned(b, not self.closed, self.failure != "unknown_context",
                              b.inference if self.failure != "restart" else (),
                              "idle" if self.failure != "yield" else "delegated",
                              not self.held, before,
                              (200,200,401) if self.failure != "health" else (503,200,401),
                              self.marker_installed)


class Boundary(unittest.TestCase):
    def setUp(self):
        self.kit = SimpleNamespace(devices=tuple("abcd"), inference=(11,12,13,14),
                                   native_sha="0"*64, check=lambda: True)
        self.site = Owner(self.kit)
        self.bound = self.site.binding

    def execute(self):
        return run(self.site, self.kit, self.bound)

    def test_once(self):
        def step(kit, op, gate, record):
            gate.before_grant()
            return "finished"
        with patch.object(stock, "pulse", side_effect=step) as p:
            self.assertEqual(self.execute(), "finished")
            self.assertEqual(self.site.events, ["claim","guard","isolate","hold","finish","restored"])
            again = Owner(self.kit)
            again.spent = True
            with self.assertRaises(RuntimeError):
                run(again, self.kit, again.binding)
            self.assertEqual(p.call_count, 1)

    def test_early_stop(self):
        for fault in ("guard", "route", "arrival", "hold", "busy", "missing", "swapped"):
            with self.subTest(fault=fault), patch.object(stock, "pulse") as p:
                o = Owner(self.kit)
                o.failure = fault
                with self.assertRaises((ValueError, RuntimeError)):
                    run(o, self.kit, o.binding)
                p.assert_not_called()
                self.assertEqual(o.returns, 1)
                if fault == "guard":
                    self.assertNotIn("isolate", o.events)

    def test_interrupted_isolation(self):
        for fault, marker, valid in (
                ("before_marker", False, True), ("after_marker", True, True),
                ("before_marker", True, False), ("after_marker", False, False),
                ("before_marker", None, False), ("before_marker", 0, False),
                ("after_marker", None, False)):
            with self.subTest(fault=fault, marker=marker), patch.object(stock, "pulse") as p:
                o = Owner(self.kit)
                o.failure = fault
                restored = o.restored
                o.restored = lambda b: replace(restored(b), marker_installed=marker)
                with self.assertRaisesRegex(RuntimeError, "interrupted isolation") as ctx:
                    run(o, self.kit, o.binding)
                p.assert_not_called()
                self.assertEqual(o.events, ["claim", "guard", "isolate", "finish", "restored"])
                self.assertEqual(bool(getattr(ctx.exception, "__notes__", [])), not valid)

    def test_no_unchanged_credit_after_isolation(self):
        self.site.failure = "route"
        restored = self.site.restored
        def claim_unchanged(b):
            self.site.row.update(revision=2)
            return replace(restored(b), marker_installed=False)
        with patch.object(self.site, "restored", side_effect=claim_unchanged):
            with self.assertRaisesRegex(RuntimeError, "drain timeout") as ctx:
                self.execute()
        self.assertIn("return unconfirmed", ctx.exception.__notes__[0])

    def test_yielding_stock(self):
        for mode, demand, valid in (("hot", True, True), ("delegated", True, True),
                                    ("hot", False, False), ("paused", True, False)):
            with self.subTest(mode=mode, demand=demand), patch.object(stock, "pulse"):
                o = Owner(self.kit)
                restored = o.restored
                def yielded(b):
                    proof = restored(b)
                    if demand:
                        o.row["admitted"] += 1
                        o.row["active"] += 1
                    return replace(proof, stock=mode)
                o.restored = yielded
                if valid:
                    run(o, self.kit, o.binding)
                else:
                    with self.assertRaises(RuntimeError):
                        run(o, self.kit, o.binding)

    def test_metrics_identity_and_phase(self):
        def counters(held):
            return stock.counters(self.site, self.bound, held=held)
        baseline = counters(False)
        with self.assertRaises(RuntimeError):
            counters(True)
        self.site.held = True
        with self.assertRaises(RuntimeError):
            counters(False)
        original = self.site.metrics(self.bound)
        labels = 'engine="0",model_name="sample"'
        reordered = original.replace(labels, 'model_name="sample",engine="0"', 1)
        with patch.object(self.site, "metrics", return_value=reordered):
            self.assertEqual(counters(True), baseline)
        bad = [original.replace(labels, item, 1) for item in (
            'engine="0"', 'model_name="sample"', 'engine="0",model_name=""',
            'engine="0",model_name="other"', 'engine="1",model_name="sample"',
            labels + ',engine="0"', labels + ',model_name="sample"', labels + ',other="x"')]
        bad.extend((original + original, original + "vllm:num_requests_waiting 0\n",
                    original.rstrip(), original.encode()))
        for raw in bad:
            with patch.object(self.site, "metrics", return_value=raw), self.assertRaises(RuntimeError):
                counters(True)

    def test_no_return_credit(self):
        for fault in ("finish", "health", "restart", "unknown_context", "no_get", "yield"):
            with self.subTest(fault=fault), patch.object(stock, "pulse"):
                o = Owner(self.kit)
                o.failure = fault
                with self.assertRaises(RuntimeError):
                    run(o, self.kit, o.binding)
                self.assertEqual(o.returns, 1)

    def test_primary_error_survives(self):
        self.site.failure = "double"
        with self.assertRaisesRegex(RuntimeError, "HOLD") as ctx:
            self.execute()
        self.assertIn("return unconfirmed", ctx.exception.__notes__[0])
        self.assertEqual(self.site.returns, 1)

    def test_binding_and_reserve(self):
        for delta in [dict(history=(1,0)),dict(native_sha="1"*64),dict(gateway=(20,"e"*32,2)),
                      dict(inference=(11,12,13,15)),dict(expires=boot()+250*SECOND)]:
            with self.subTest(delta=delta), self.assertRaises((RuntimeError, ValueError)):
                run(self.site, self.kit, replace(self.bound, **delta))
            self.assertEqual(self.site.events, [])

    def test_counter_change(self):
        def change(kit, op, gate, record):
            self.site.row["unknown"] += 1
            self.site.row["admitted"] += 1
            self.assertTrue(gate.lost.wait(.2))
            self.assertFalse(gate.safe())
        with patch.object(stock, "pulse", side_effect=change), self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.site.returns, 1)

    def test_external_stop_is_immediate(self):
        def at_grant(kit, op, gate, record):
            self.site.withdrawn.set()
            self.assertFalse(gate.safe())
            self.assertFalse(gate.covers(stock.monotonic_ns()+stock.MS))
        with patch.object(stock, "pulse", side_effect=at_grant), self.assertRaises(RuntimeError):
            self.execute()
        self.assertIn("restored", self.site.events)

    def test_late_sample_does_not_restore_freshness(self):
        original = self.site.row
        idle = stock.Idle(dict(original,at=1), unknown_floor=1)
        row = dict(original, at=10, interval=[5, 200_000_000], revision=3)
        self.assertTrue(idle.drain(row, row["interval"]))
        watch = stock.Watch(self.site, self.bound, idle)
        watch.last = 10
        with patch.object(stock, "boot", return_value=60*stock.MS):
            with self.assertRaisesRegex(RuntimeError, "observation gap"):
                watch.observe(dict(row, at=40*stock.MS))
        self.assertEqual(watch.last, 10)

    def test_prior_preemption_is_not_current_demand(self):
        self.site.failure = "prior_preemption"
        with patch.object(stock, "pulse", return_value="finished"):
            self.assertEqual(self.execute(), "finished")

    def test_r43_missing_or_zero_swapped(self):
        for failure in (None, "swapped_zero"):
            with self.subTest(failure=failure):
                owner = Owner(self.kit)
                owner.failure = failure
                with patch.object(stock, "pulse", return_value="finished"):
                    self.assertEqual(run(owner, self.kit, owner.binding), "finished")

    def test_tokens_changed_without_current_demand(self):
        for failure in ("new_tokens", "new_preemptions"):
            with self.subTest(failure=failure):
                owner = Owner(self.kit)
                owner.failure = failure
                def step(kit, op, gate, record):
                    gate.before_grant()
                with patch.object(stock, "pulse", side_effect=step), \
                        self.assertRaisesRegex(RuntimeError, "demand"):
                    run(owner, self.kit, owner.binding)
                self.assertIn("restored", owner.events)


    def test_return_checked_after_loss(self):
        for fault in ("health", "restart", "unknown_context", "no_get", None):
            with self.subTest(fault=fault), patch.object(stock, "pulse",
                    side_effect=RuntimeError("measurement lost")):
                o = Owner(self.kit)
                o.failure = fault
                with self.assertRaisesRegex(RuntimeError, "measurement lost") as ctx:
                    run(o, self.kit, o.binding)
                self.assertEqual(bool(getattr(ctx.exception, "__notes__", [])), bool(fault))
                self.assertEqual(o.returns, 1)

    def test_defer_before_change(self):
        for k in ("active", "pending"):
            o = Owner(self.kit)
            o.row[k] = 1
            if k == "active":
                o.row["admitted"] += 1
            with self.assertRaisesRegex(RuntimeError, "defer"):
                run(o, self.kit, o.binding)
            self.assertEqual(o.events, [])

    def test_static_reconciled_cancellation_only(self):
        obj = self.site
        obj.row.update(admitted=12, cancelled=1, cancelled_slot="d"*64)
        with self.assertRaisesRegex(ValueError, "unreconciled"):
            self.execute()
        obj.binding = self.bound = replace(self.bound, cancelled=(1, "d"*64))
        with patch.object(stock, "pulse", return_value="finished"):
            self.assertEqual(self.execute(), "finished")
        row = dict(obj.row, at=10)
        check = stock.Idle(row, unknown_floor=1, cancelled=self.bound.cancelled)
        with self.assertRaisesRegex(ValueError, "history"):
            check.drain(dict(row, at=12, revision=5, interval=[11, 99],
                             cancelled_slot="f"*64), (11, 99))
