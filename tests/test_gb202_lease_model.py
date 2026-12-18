"""Синтетические проверки, без системных часов, таймеров, GPU, сети и управления."""

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.lease_model import (
    EMPTY,
    SHAPES,
    Frame,
    Grant,
    Lease,
    Process,
    simulate,
    verify,
)

OLD = Process(10, 1)
CHILD = Process(11, 2)
NEW = Process(12, 3)
KEY = Lease(3, 2, True, 101, 102, 103, 104, OLD)
FIRST = Frame(
    seq=1,
    ms=0,
    issue=3,
    boot=101,
    invocation=102,
    runtime=103,
    generation=104,
    state="stock",
    holder=0,
    extra=(OLD,) * 4,
    temperature=(80, 90, 81, 79),
    free=(8206,) * 4,
    therm=(0,) * 4,
    watchdog_ms=2000,
    preflight=True,
    consent=True,
    recovery_armed=True,
    c_intact=True,
    guard_ok=True,
    ingress_known=True,
    demand=False,
    identity_ok=True,
    group_empty=True,
    stock_gone=False,
    kind="begin",
)
HELD = replace(
    FIRST, kind="sample", state="held", holder=3, stock_gone=True, extra=EMPTY
)
COOL = replace(HELD, temperature=(73, 75, 74, 75), free=(4096,) * 4)
GRANT = Grant(3, KEY.shape, 0, 10, 16, 6000)
GO = replace(COOL, kind="launch", grant=GRANT)
RUN = replace(COOL, worker=CHILD, group_empty=False, extra=(CHILD, None, None, None))
CLEAR = replace(COOL, exited=CHILD, sealed=True)
DONE = replace(CLEAR, kind="finish", verified=True, rc=0, result_shape=KEY.shape)
NO_START = replace(COOL, never_started=True, sealed=True)
STOCK = replace(
    FIRST,
    kind="sample",
    generation=105,
    extra=(NEW,) * 4,
    sealed=True,
    release_confirmed=True,
)
READY = (FIRST, HELD) + (COOL,) * 11  # 200..1200 мс
DISPATCHED = READY + (GO,)
OBSERVED = DISPATCHED + (RUN, RUN)
GOOD = OBSERVED + (DONE, CLEAR, STOCK)


def timeline(*seq, delta=100):
    return [replace(f, seq=i + 1, ms=i * delta) for i, f in enumerate(seq)]


def trace(*fs, delta=100):
    return simulate(KEY, timeline(*fs, delta=delta))


def names(log):
    return [x.name for x in log]


class Tests(unittest.TestCase):
    def test_complete(self):
        log = trace(*GOOD)
        self.assertEqual(
            names(log),
            [
                "armed",
                "hold_intent",
                "cooling",
                "ready",
                "grant_gpu0",
                "worker_seen",
                "worker_seen",
                "candidate",
                "revoke",
                "cleared",
                "automatic_release",
                "restored",
            ],
        )
        self.assertEqual(
            [log[k].deadline_ms for k in (0, 1, 2, 4, 8)],
            [60000, 5000, 5000, 11300, 151600],
        )
        self.assertEqual([e.index for e in log], list(range(1, 13)))
        self.assertTrue(all(e.issue == 3 and e.series == "auto-pair2" for e in log))

    def test_ledger(self):
        for kw in (
            {"issue": 2},
            {"issue": 4},
            {"previous_closed": False},
            {"series": "old"},
            {"shape": "all"},
            {"boot": False},
            {"runtime": 0},
            {"stock": Process(10, 0)},
        ):
            with self.assertRaises(ValueError):
                simulate(replace(KEY, **kw), timeline(*GOOD))
        with self.assertRaises(ValueError):
            trace(*GOOD, FIRST)

    def test_fail_closed_before_hold(self):
        for kw in (
            {"recovery_armed": False},
            {"c_intact": False},
            {"guard_ok": False},
            {"consent": False},
            {"ingress_known": False},
            {"demand": True},
            {"demand": None},
            {"identity_ok": False},
            {"temperature": (92,) * 4},
            {"temperature": (80,) * 3},
            {"free": (511,) * 4},
            {"holder": 1},
            {"extra": EMPTY},
            {"worker": CHILD},
            {"group_empty": False},
            {"preflight": False},
            {"temperature": (90, 91, 90, 90)},
            {"therm": (0, 32, 0, 0)},
            {"therm": (0, 0, 0)},
            {"therm": (False,) * 4},
            {"watchdog_ms": 2001},
            {"series": "old"},
            {"boot": 99},
            {"generation": 100},
            {"issue": 4},
        ):
            self.assertEqual(names(trace(replace(FIRST, **kw))), ["declined"], kw)

    def test_cooling_and_cutoffs(self):
        for kw in (
            {"temperature": (80, 88, 80, 80)},
            {"free": (4095,) * 4},
            {"temperature": (92,) * 4},
            {"free": (2047,) * 4},
        ):
            self.assertNotIn("grant_gpu0", names(trace(*READY, replace(GO, **kw))))
        log = trace(FIRST, *([HELD] * 40), GO, NO_START, STOCK, delta=500)
        e = next(e for e in log if e.name == "revoke")
        self.assertEqual((e.ms, e.reason), (751, "observation"))
        self.assertNotIn("grant_gpu0", names(log))
        self.assertEqual(log[-1].name, "restored")

    def test_partial_departure(self):
        retiring = replace(
            HELD, state="stopping", stock_gone=False, extra=(OLD, None, OLD, None)
        )
        self.assertEqual(trace(FIRST, retiring, *GOOD[1:])[-1].name, "restored")
        log = trace(
            FIRST, retiring, replace(retiring, extra=(OLD,) * 4), NO_START, STOCK
        )
        self.assertNotIn("grant_gpu0", names(log))
        self.assertEqual(log[-1].name, "restored")

    def test_exact_five_second_limit_includes_departure(self):
        stopping = replace(HELD, state="stopping", stock_gone=False)
        # Уход спустя 4 с. Пять точек через 250 мс дают ровно секунду к 5 с.
        fs = timeline(
            FIRST,
            *([stopping] * 15),
            *([COOL] * 5),
            GO,
            RUN,
            RUN,
            DONE,
            CLEAR,
            STOCK,
            delta=250,
        )
        log = simulate(KEY, fs)
        self.assertEqual([e.ms for e in log if e.name == "ready"], [5000])
        self.assertIn("candidate", names(log))
        delayed = [replace(f, ms=f.ms + 1) if f.ms >= 4000 else f for f in fs]
        log = simulate(KEY, delayed)
        self.assertEqual(
            [(e.ms, e.reason) for e in log if e.name == "revoke"], [(5000, "cooling")]
        )
        self.assertNotIn("grant_gpu0", names(log))

    def test_hold_time_does_not_count_before_departure(self):
        stopping = replace(COOL, state="stopping", stock_gone=False)
        log = trace(FIRST, *([stopping] * 10), COOL, GO, NO_START, STOCK)
        self.assertNotIn("ready", names(log))
        self.assertNotIn("grant_gpu0", names(log))
        self.assertEqual(log[-1].name, "restored")

    def test_continuous_second_and_each_board(self):
        for i in range(4):
            for field, value in (("temperature", 76), ("free", 4095), ("therm", 64)):
                vs = list(getattr(COOL, field))
                vs[i] = value
                bad = replace(COOL, **{field: tuple(vs)})
                log = trace(*READY[:-1], bad, COOL, GO, NO_START, STOCK)
                self.assertNotIn("grant_gpu0", names(log), (i, field))
                # Тепловой флаг прекращает передачу. Пассивное охлаждение
                # при допустимых показаниях может начаться заново до 5 с.
                log = trace(
                    *READY[:-1], bad, *([COOL] * 11), GO, *GOOD[len(DISPATCHED) :]
                )
                self.assertEqual("candidate" in names(log), field != "therm")

    def test_gap_and_just_under_one_second(self):
        fs = timeline(FIRST, *([COOL] * 5), GO, RUN, RUN, DONE, CLEAR, STOCK, delta=250)
        self.assertIn("candidate", names(simulate(KEY, fs)))
        # Уменьшаем последний шаг и одновременно сдвигаем все следующие точки.
        short = [replace(f, ms=f.ms - 1) if f.ms >= 1250 else f for f in fs]
        self.assertNotIn("ready", names(simulate(KEY, short)))
        for t in (500, 1500):
            delayed = [replace(f, ms=f.ms + 1) if f.ms >= t else f for f in fs]
            log = simulate(KEY, delayed)
            self.assertEqual(
                [(e.ms, e.reason) for e in log if e.name == "revoke"],
                [(t + 1, "observation")],
            )
            self.assertNotIn("grant_gpu0", names(log))

    def test_recheck_guard_and_no_idle_hold(self):
        for kw in (
            {"temperature": (75, 76, 75, 75)},
            {"free": (4096,) * 3 + (4095,)},
            {"therm": (0, 0, 32, 0)},
            {"preflight": False},
            {"watchdog_ms": 1999},
            {"guard_ok": False},
            {"recovery_armed": False},
            {"grant": None},
            {"grant_in_progress": True},
            {"sealed": True},
        ):
            self.assertNotIn("grant_gpu0", names(trace(*READY, replace(GO, **kw))), kw)
        self.assertNotIn("grant_gpu0", names(trace(*READY, COOL, GO)))
        sending = replace(COOL, grant_in_progress=True)
        self.assertIn("grant_gpu0", names(trace(*READY, sending, GO)))
        self.assertNotIn(
            "grant_gpu0", names(trace(*READY, replace(sending, demand=True), GO))
        )

    def test_shape_and_command_assignment(self):
        for kw in (
            {"issue": 4},
            {"shape": SHAPES[1]},
            {"pairs": 9},
            {"reps": 17},
            {"device": 1},
            {"device": False},
            {"timeout_ms": 6001},
        ):
            bad = replace(GO, grant=replace(GRANT, **kw))
            self.assertNotIn("grant_gpu0", names(trace(*READY, bad)), kw)
        for shape in SHAPES:
            grant = replace(GO, grant=replace(GRANT, shape=shape))
            result = replace(DONE, result_shape=shape)
            fs = timeline(*READY, grant, RUN, RUN, result, CLEAR, STOCK)
            self.assertIn("candidate", names(simulate(replace(KEY, shape=shape), fs)))
        self.assertNotIn(
            "candidate", names(trace(*OBSERVED, replace(DONE, result_shape=SHAPES[1])))
        )
        self.assertNotIn(
            "candidate", names(trace(*OBSERVED, replace(DONE, timed_out=True)))
        )

    def test_arm_is_not_reset_by_hold(self):
        arm = replace(FIRST, kind="arm")
        idle = replace(FIRST, kind="sample")
        early = (arm,) + (idle,) * 89  # begin ровно через 45 секунд
        log = trace(*early, FIRST, delta=500)
        self.assertEqual([e.deadline_ms for e in log if e.name == "armed"], [60000])
        self.assertEqual(
            [e.deadline_ms for e in log if e.name == "hold_intent"], [50000]
        )
        log = trace(*early, idle, FIRST, delta=500)
        self.assertNotIn("hold_intent", names(log))
        log = trace(arm, *([idle] * 120), delta=500)
        self.assertEqual(
            (log[-1].name, log[-1].ms, log[-1].reason), ("declined", 60000, "transfer")
        )
        for f in (
            arm,
            replace(FIRST, demand=True),
            replace(FIRST, preflight=False),
            replace(FIRST, temperature=(91,) * 4),
        ):
            self.assertNotIn("hold_intent", names(trace(arm, f)))

    def test_full_ten_seconds_reserved(self):
        arm, idle = replace(FIRST, kind="arm"), replace(FIRST, kind="sample")
        sending = replace(COOL, grant_in_progress=True)
        # Допуск на 45000, готовность на 46200, запуск на 50000.
        fs = timeline(arm, *([idle] * 449), *READY, *([sending] * 37), GO, delta=100)
        log = simulate(KEY, fs)
        self.assertEqual(
            [(e.ms, e.deadline_ms) for e in log if e.name == "grant_gpu0"],
            [(50000, 60000)],
        )
        fs[-1] = replace(fs[-1], ms=50001)
        self.assertNotIn("grant_gpu0", names(simulate(KEY, fs)))

    def test_exit_must_be_confirmed_before_7500(self):
        fs = timeline(*DISPATCHED, *([RUN] * 74), DONE, CLEAR, STOCK)
        self.assertEqual(fs[-3].ms - fs[len(READY)].ms, 7500)
        log = simulate(KEY, fs)
        self.assertNotIn("candidate", names(log))
        self.assertEqual(log[-1].name, "restored")
        fs[-3] = replace(fs[-3], ms=fs[-3].ms - 1)
        self.assertIn("candidate", names(simulate(KEY, fs)))

    def test_watchdog_and_recovery_are_distinct(self):
        log = trace(*OBSERVED, replace(RUN, demand=True))
        self.assertEqual(
            [(e.name, e.ms) for e in log[-4:]],
            [
                ("revoke", 1600),
                ("watchdog_due", 3600),
                ("clearance_unproven", 11300),
                ("unresolved", 151600),
            ],
        )
        self.assertNotIn("automatic_release", names(log))
        log = trace(*OBSERVED, replace(RUN, demand=True), CLEAR, STOCK)
        self.assertNotIn("watchdog_due", names(log))
        self.assertEqual(log[-1].name, "restored")

    def test_demand_at_each_edge(self):
        for index in range(1, len(OBSERVED) + 1):
            cancelled = replace(GOOD[index], demand=True)
            cleanup = replace(
                NO_START if index < len(DISPATCHED) else CLEAR, demand=True
            )
            log = trace(*GOOD[:index], cancelled, cleanup, replace(STOCK, demand=True))
            self.assertNotIn("candidate", names(log))
            self.assertEqual(next(e for e in log if e.name == "revoke").ms, 100 * index)
            self.assertEqual(
                names(log)[-3:], ["cleared", "automatic_release", "restored"]
            )
        log = trace(*GOOD[:-2], replace(CLEAR, demand=True), STOCK)
        self.assertIn("candidate", names(log))
        self.assertEqual(log[-1].name, "restored")

    def test_hold_race(self):
        stop = replace(FIRST, kind="sample", demand=True)
        self.assertEqual(
            names(trace(FIRST, stop, replace(stop, sealed=True, never_started=True))),
            ["armed", "hold_intent", "revoke", "unchanged"],
        )
        log = trace(FIRST, stop, replace(stop, never_started=True), NO_START, STOCK)
        self.assertEqual(
            names(log)[-4:], ["blocked", "cleared", "automatic_release", "restored"]
        )

    def test_timer_independent_of_messages(self):
        for prefix in (GOOD[:1], GOOD[:2], DISPATCHED, GOOD[: len(DISPATCHED) + 1]):
            log = trace(*prefix)
            t = (len(prefix) - 1) * 100 + (251 if prefix == GOOD[:2] else 850)
            self.assertEqual(
                [(e.ms, e.source) for e in log if e.name == "revoke"], [(t, 0)]
            )
            self.assertEqual((log[-1].ms, log[-1].name), (t + 150000, "unresolved"))
            self.assertNotIn("automatic_release", names(log))
            self.assertIn("clearance_unproven", names(log))

    def test_slice_and_transfer(self):
        # После выхода на 100% бюджет команды не сдвигается ни одним снимком.
        log = trace(*DISPATCHED, *([RUN] * 100), CLEAR, STOCK)
        self.assertEqual(
            [(x.ms, x.reason) for x in log if x.name == "revoke"], [(8800, "slice")]
        )
        self.assertNotIn("candidate", names(log))
        self.assertEqual([x.ms for x in log if x.name == "watchdog_due"], [10800])
        self.assertEqual([x.ms for x in log if x.name == "clearance_unproven"], [11300])
        self.assertEqual(log[-1].name, "restored")
        stopping = replace(HELD, state="stopping", stock_gone=False)
        log = trace(FIRST, *([stopping] * 118), NO_START, STOCK, delta=500)
        self.assertEqual(
            [(x.ms, x.reason) for x in log if x.name == "revoke"], [(5000, "cooling")]
        )
        self.assertNotIn("grant_gpu0", names(log))
        log = trace(FIRST, *([stopping] * 109), HELD, GO, NO_START, STOCK, delta=500)
        self.assertNotIn("grant_gpu0", names(log))

    def test_faults(self):
        for kw in (
            {"demand": True},
            {"ingress_known": False},
            {"identity_ok": False},
            {"guard_ok": False},
            {"c_intact": False},
            {"boot": 102},
            {"invocation": 99},
            {"runtime": 89},
            {"generation": 90},
            {"holder": 2},
            {"issue": 1},
            {"temperature": (92,) * 4},
            {"free": (2047,) * 4},
            {"kind": "launch"},
            {"extra": (None, CHILD, None, None)},
            {"worker": Process(11, 3)},
        ):
            log = trace(*GOOD[: len(DISPATCHED) + 1], replace(RUN, **kw), CLEAR, STOCK)
            self.assertNotIn("candidate", names(log), kw)
            self.assertEqual(names(log).count("grant_gpu0"), 1)
            self.assertEqual(names(log)[-1], "restored")

    def test_exit_evidence(self):
        for kw in (
            {"verified": False},
            {"rc": False},
            {"rc": None},
            {"rc": 1},
            {"exited": Process(11, 3)},
            {"sealed": False},
            {"group_empty": False},
        ):
            self.assertNotIn(
                "candidate", names(trace(*OBSERVED, replace(DONE, **kw), CLEAR, STOCK))
            )
        self.assertNotIn(
            "candidate", names(trace(*GOOD[: len(DISPATCHED) + 1], DONE, CLEAR, STOCK))
        )
        self.assertNotIn(
            "candidate",
            names(trace(*OBSERVED, replace(RUN, extra=EMPTY), RUN, CLEAR, STOCK)),
        )
        self.assertIn(
            "candidate",
            names(
                trace(*DISPATCHED, replace(RUN, extra=EMPTY), *GOOD[len(DISPATCHED) :])
            ),
        )

    def test_no_blind_release(self):
        for kw in (
            {"holder": 7},
            {"boot": 1},
            {"generation": 1},
            {"runtime": 1},
            {"c_intact": False},
            {"sealed": False},
            {"state": "stock"},
            {"group_empty": False},
            {"extra": RUN.extra},
            {"never_started": True},
            {"temperature": (92,) * 4},
            {"free": (511,) * 4},
            {"exited": Process(11, 9)},
            {"exited": None},
            {"stock_gone": False},
        ):
            log = trace(*GOOD[:-2], replace(CLEAR, **kw))
            self.assertNotIn("automatic_release", names(log), kw)
            self.assertEqual(log[-1].name, "unresolved")
        log = trace(*GOOD[:-2], RUN, CLEAR, CLEAR, STOCK)
        self.assertEqual(names(log).count("automatic_release"), 1)
        self.assertEqual(log[-1].name, "restored")

    def test_recovery_with_lost_initial_observation(self):
        lost = replace(COOL, ms=2200, seq=len(DISPATCHED) + 1, ingress_known=False)
        fs = timeline(*DISPATCHED) + [lost]
        clear = replace(CLEAR, ms=2300, seq=len(DISPATCHED) + 2)
        self.assertNotIn("automatic_release", names(simulate(KEY, fs + [clear])))
        independently_bound = replace(clear, launch_record=CHILD)
        log = simulate(
            KEY,
            fs
            + [independently_bound, replace(STOCK, ms=2400, seq=len(DISPATCHED) + 3)],
        )
        self.assertEqual(names(log)[-3:], ["cleared", "automatic_release", "restored"])
        self.assertNotIn("candidate", names(log))
        changed = replace(CLEAR, launch_record=Process(11, 99))
        self.assertNotIn("automatic_release", names(trace(*GOOD[:-2], changed)))

    def test_confirm_new_generation(self):
        for kw in (
            {"generation": 104},
            {"runtime": 1},
            {"boot": 1},
            {"holder": 3},
            {"extra": (NEW,) * 3 + (None,)},
            {"extra": (OLD,) * 4},
            {"release_confirmed": False},
            {"c_intact": False},
            {"identity_ok": False},
        ):
            log = trace(*GOOD[:-1], replace(STOCK, **kw))
            self.assertEqual(log[-1].name, "unresolved", kw)
            self.assertEqual(names(log).count("automatic_release"), 1)

    def test_overdue_recovery(self):
        fs = timeline(*GOOD)
        fs[-1] = replace(fs[-1], ms=151600)
        self.assertEqual(simulate(KEY, fs)[-1].name, "unresolved")

    def test_order_and_audit(self):
        fs = timeline(*GOOD)
        log = simulate(KEY, fs)
        self.assertTrue(verify(KEY, fs, log))
        self.assertFalse(verify(KEY, fs, log[:-1]))
        self.assertFalse(verify(KEY, fs, (log[1], log[0], *log[2:])))
        self.assertFalse(verify(KEY, fs, (replace(log[0], ms=1), *log[1:])))
        self.assertFalse(verify(KEY, fs, (replace(log[0], index=True), *log[1:])))
        fs2 = timeline(*GOOD)
        log2 = simulate(KEY, fs2)
        fs2[2] = replace(fs2[2], temperature=(74,) * 4)
        self.assertFalse(verify(KEY, fs2, log2))
        lost = fs[:3] + fs[4:]
        self.assertNotIn("candidate", names(simulate(KEY, lost)))
        fs[2] = replace(fs[2], ms=fs[1].ms)
        with self.assertRaises(ValueError):
            simulate(KEY, fs)


class ReturnEvidenceTests(unittest.TestCase):
    def assert_review(self, frames, releases, terminal):
        events = trace(*frames)
        log = names(events)
        self.assertTrue(verify(KEY, timeline(*frames), events))
        self.assertLessEqual(log.count("grant_gpu0"), 1)
        self.assertEqual(log.count("automatic_release"), releases)
        self.assertEqual(log[-1], terminal)

    def test_returnobs1(self):
        # The first ten rows expose wrong decisions in the archived candidate.
        gone = replace(COOL, kind="revoke")
        saved = replace(COOL, launch_record=CHILD, demand=True)
        hot = replace(saved, temperature=(92,) * 4)
        partial = replace(saved, extra=())
        other = replace(CHILD, birth=CHILD.birth + 1)
        late = replace(STOCK, launch_record=CHILD)
        cases = {
            "before_held": (
                (FIRST, replace(HELD, launch_record=CHILD), NO_START, STOCK),
                0,
                "unresolved",
            ),
            "before_grant": ((*READY, saved, NO_START, STOCK), 0, "unresolved"),
            "hot_drain": ((*DISPATCHED, gone, hot, NO_START, STOCK), 0, "unresolved"),
            "partial_drain": (
                (*DISPATCHED, gone, partial, NO_START, STOCK),
                0,
                "unresolved",
            ),
            "missing_on_revoke": (
                (*DISPATCHED, partial, NO_START, STOCK),
                0,
                "unresolved",
            ),
            "denial_then_exit": (
                (*DISPATCHED, saved, NO_START, CLEAR, STOCK),
                0,
                "unresolved",
            ),
            "late_record": ((*DISPATCHED, gone, NO_START, late), 1, "unresolved"),
            "late_then_clean": (
                (
                    *DISPATCHED,
                    gone,
                    NO_START,
                    replace(late, release_confirmed=False),
                    STOCK,
                ),
                1,
                "unresolved",
            ),
            "late_conflicting_birth": (
                (*DISPATCHED, RUN, gone, CLEAR, replace(STOCK, launch_record=other)),
                1,
                "unresolved",
            ),
            "late_conflicting_seal": (
                (*DISPATCHED, RUN, gone, CLEAR, replace(STOCK, never_started=True)),
                1,
                "unresolved",
            ),
            "changed_during_drain": (
                (
                    *DISPATCHED,
                    RUN,
                    gone,
                    replace(COOL, launch_record=other),
                    CLEAR,
                    STOCK,
                ),
                0,
                "unresolved",
            ),
            "acknowledged_exit": ((*DISPATCHED, saved, CLEAR, STOCK), 1, "restored"),
            "exact_late_copy": ((*DISPATCHED, RUN, gone, CLEAR, late), 1, "restored"),
            "unrelated_observation": (
                (*DISPATCHED, gone, replace(saved, issue=4), NO_START, STOCK),
                1,
                "restored",
            ),
            "recovered_read": (
                (*DISPATCHED, RUN, gone, replace(CLEAR, extra=()), CLEAR, STOCK),
                1,
                "restored",
            ),
            "adoption_after_gap": (
                (
                    *DISPATCHED,
                    gone,
                    partial,
                    replace(CLEAR, launch_record=CHILD),
                    STOCK,
                ),
                1,
                "restored",
            ),
            "no_grant": ((*READY, gone, NO_START, STOCK), 1, "restored"),
            "success": (GOOD, 1, "restored"),
        }
        for label, (frames, releases, terminal) in cases.items():
            with self.subTest(case=label):
                self.assert_review(frames, releases, terminal)

    def test_partial_record_cannot_prove_worker_identity(self):
        partial = replace(COOL, extra=(), launch_record=CHILD)
        for cleanup in (
            CLEAR,
            NO_START,
            replace(CLEAR, launch_record=Process(CHILD.pid, 9)),
        ):
            with self.subTest(cleanup=cleanup):
                self.assert_review(
                    (*DISPATCHED, partial, cleanup, STOCK), 0, "unresolved"
                )

    def test_late_live_worker_cannot_be_forgotten(self):
        for evidence in (RUN, replace(STOCK, exited=Process(CHILD.pid, 10))):
            with self.subTest(evidence=evidence):
                self.assert_review((*GOOD[:-1], evidence, STOCK), 1, "unresolved")

    def test_invalid_record_never_counts_as_an_exit(self):
        for record in (OLD, Process(11, True), Process(0, 3), Process(OLD.pid, 8)):
            bad = replace(COOL, launch_record=record, demand=True)
            with self.subTest(record=record):
                self.assert_review((*DISPATCHED, bad, NO_START, STOCK), 0, "unresolved")

    def test_exit_must_not_use_another_holders_identity(self):
        for frame in (
            replace(RUN, holder=4),
            replace(COOL, holder=4, launch_record=CHILD),
        ):
            with self.subTest(frame=frame):
                self.assert_review((*DISPATCHED, frame, CLEAR, STOCK), 0, "unresolved")
                independent = replace(CLEAR, launch_record=CHILD)
                self.assert_review(
                    (*DISPATCHED, frame, independent, STOCK), 1, "restored"
                )

    def test_incomplete_rejection_conflicts_with_known_launch(self):
        partial = replace(NO_START, extra=())
        self.assert_review((*DISPATCHED, RUN, partial, CLEAR, STOCK), 0, "unresolved")

    def test_two_confirmed_workers_in_one_slice(self):
        other = replace(CHILD, birth=CHILD.birth + 1)
        second = replace(RUN, worker=other, extra=(other, None, None, None))
        self.assert_review((*DISPATCHED, RUN, second, CLEAR, STOCK), 0, "unresolved")

    def test_new_stock_cannot_be_the_exited_worker(self):
        invalid = replace(STOCK, extra=(CHILD,) * 4)
        self.assert_review((*GOOD[:-1], invalid), 1, "unresolved")
        reused = replace(CHILD, birth=CHILD.birth + 1)
        self.assert_review(
            (*GOOD[:-1], replace(STOCK, extra=(reused,) * 4)), 1, "restored"
        )

    def test_incompatible_sealed_exit_never_authenticates_a_launch(self):
        revoke = replace(COOL, kind="revoke")
        wrong = replace(CLEAR, exited=Process(CHILD.pid, 9))
        bound = replace(CLEAR, launch_record=CHILD)
        for frames in ((RUN, revoke, wrong, CLEAR), (revoke, wrong, bound)):
            with self.subTest(frames=frames):
                self.assert_review((*DISPATCHED, *frames, STOCK), 0, "unresolved")
        self.assert_review((*DISPATCHED, revoke, CLEAR, CLEAR, STOCK), 0, "unresolved")
        self.assert_review((*DISPATCHED, revoke, CLEAR, bound, STOCK), 1, "restored")

    def test_occupied_group_precludes_no_launch_but_cannot_bind_identity(self):
        busy = replace(COOL, kind="revoke", group_empty=False, extra=RUN.extra)
        for cleanup in (CLEAR, NO_START):
            with self.subTest(cleanup=cleanup):
                self.assert_review((*DISPATCHED, busy, cleanup, STOCK), 0, "unresolved")
        bound = replace(CLEAR, launch_record=CHILD)
        self.assert_review((*DISPATCHED, busy, bound, STOCK), 1, "restored")


if __name__ == "__main__":
    unittest.main()
