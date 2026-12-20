"""Independent negative cases for a temporary stop. All inputs are synthetic."""

import unittest
from dataclasses import replace

from tools import clock_backstop64 as rate
from tools.clock_backstop64 import Guard, Snapshot, review

S = rate.SCALE
BASE = rate.Baseline("event-01", "boot-01", rate.Rate(10000, -8 * S), True, 0x40)
GUARD = Guard(BASE.window, BASE.boot, "fence-01", *([True] * 9))


def snapshot(i, speed=BASE.rate):
    t = i * rate.MS * 20
    r = rate.Reading(
        BASE.window,
        BASE.boot,
        t,
        t,
        100 * rate.NS + t,
        t,
        speed,
        5,
        0x40,
        16_000_000,
        True,
        True,
        True,
    )
    return Snapshot(GUARD.generation, r, 0, 0, True, span_ns=20_000)


NOMINAL = tuple(snapshot(i) for i in range(1, 5))
NOW = 90 * rate.MS


def modified(index, **fields):
    rows = list(NOMINAL)
    row = rows[index]
    update = {k: fields.pop(k) for k in tuple(fields) if k in vars(row.reading)}
    rows[index] = replace(row, reading=replace(row.reading, **update), **fields)
    return tuple(rows)


def check(rows=NOMINAL, guard=GUARD, confirmed=False, now=NOW):
    return review(BASE, guard, rows, write_confirmed=confirmed, now_boot_ns=now)


def reject(reason, *args, **kwargs):
    try:
        check(*args, **kwargs)
    except rate.Blocked as exc:
        assert str(exc) == reason, (reason, str(exc))
    else:
        raise AssertionError(reason)


def case_temporary_only():
    result = check()
    assert result.unresolved and not result.old_verified and not result.full_rollback
    assert not result.gpu_ok and not result.synchronized
    assert result.state == "temporary-regulators-stopped"


def case_failed_stop_phase_queues():
    for index in range(4):
        for value in (1, -1, None, False):
            reject("offset", modified(index, offset_native=value))
            reject("single-shot", modified(index, single_remaining_us=value))
        reject(
            "inconsistent-phase-pair", modified(index, same_identity_state_rate=False)
        )
        for flag in (1, 2, 4, 8):
            reject("pll-pps-fll", modified(index, status=0x40 | flag))
        for flag in (0x10, 0x20, 0x800):
            reject("leap-or-clock-error", modified(index, status=0x40 | flag))
        for phase in (1, 2, 3, 4):
            reject("kernel-state", modified(index, state=phase))


def case_counterexample_no_write():
    for speed, flag in ((rate.Rate(10000, 70 * S), 0x40), (BASE.rate, 0x41)):
        rows = tuple(
            replace(x, reading=replace(x.reading, rate=speed, status=flag))
            for x in NOMINAL
        )
        a, b, c, d = (x.reading for x in rows)
        # Existing low-rate helper returns success if the caller overclaims
        # no_pending_change. It alone cannot establish that precondition.
        assert (
            rate._rate_only_check(BASE, (a, b), (c, d), write_confirmed=False) == speed
        )
        reject("pll-pps-fll" if flag == 0x41 else "changed-base-or-residual-slew", rows)


def case_authorized_readback_trace_only():
    for sign in (-1, 1):
        high = rate.Rate(10000 + 21 * sign, sign * S // 4)
        rows = (snapshot(1, high), snapshot(2, high), *NOMINAL[2:])
        assert check(rows, confirmed=True).unresolved
        for bad in (False, None, 1):
            reject("write-indeterminate", rows, confirmed=bad)
        reject("readback-mismatch", (*rows[:3], snapshot(4, high)), confirmed=True)
        reject("pll-pps-fll", (*rows[:3], modified(3, status=0x41)[3]), confirmed=True)
        reject(
            "single-shot",
            (*rows[:3], modified(3, single_remaining_us=-10)[3]),
            confirmed=True,
        )


def case_delayed_restart_and_competing_writer():
    for key in vars(GUARD):
        if type(getattr(GUARD, key)) is bool:
            for no_proof in (False, None, 1):
                reject(key, guard=replace(GUARD, **{key: no_proof}))
    for index in range(4):
        reject("writer-not-gone", modified(index, writers_absent=False))
        reject("job-or-phase-pending", modified(index, no_pending_change=False))
        reject("lease-still-valid", modified(index, fenced=False))
        reject("wrong-boot", modified(index, boot="rebooted"))
        reject("wrong-window", modified(index, window="another"))
        reject("stale-generation", modified(index, generation="obsolete"))


def case_scope_and_expiry():
    reject("scope", guard=replace(GUARD, boot="old"))
    reject("generation", guard=replace(GUARD, generation=""))
    reject("expired", now=NOMINAL[0].reading.boot_ns + rate.TTL)
    reject("expired", now=0)
    reject("four-snapshots", NOMINAL[:3])
    reject("gap-or-suspend", modified(2, boot_ns=61 * rate.MS))
    reject("wall-discontinuity", modified(2, wall_ns=100 * rate.NS + 63 * rate.MS))


def case_same_observables_are_not_proof():
    # The same paired readback can occur with a stale launch job or an
    # in-flight kernel adjustment. They are separate evidence obligations.
    assert check().unresolved
    for missing in (
        "persistent_holds",
        "other_writers_excluded",
        "kernel_residual_excluded",
        "no_scheduled_jump",
    ):
        reject(missing, NOMINAL, guard=replace(GUARD, **{missing: False}))


def case_late_answer_after_safe_first_response():
    # Deterministic branch model for a non-spike response in 255.4 manager.
    def branch(offset_ns):
        return "slew" if abs(offset_ns) < 400 * rate.MS else "step"

    for sign in (-1, 1):
        for later in (400 * rate.MS, 837 * rate.MS):
            assert [branch(x) for x in (sign * 399 * rate.MS, sign * later)] == [
                "slew",
                "step",
            ]
            reject(
                "old_start_paths_excluded",
                guard=replace(GUARD, old_start_paths_excluded=False),
            )
    reject("no_scheduled_jump", guard=replace(GUARD, no_scheduled_jump=False))


def case_interrupted_chronyd_initialisation():
    # sys_timex.c uses separate calls for enabling the PLL at zero offset
    # and clearing it. Failure between these calls cannot be elided.
    midway = tuple(replace(x, reading=replace(x.reading, status=0x41)) for x in NOMINAL)
    reject("pll-pps-fll", midway)
    assert all(x.offset_native == 0 and x.single_remaining_us == 0 for x in midway)
    # A missing read must not be transformed into a fictitious zero.
    reject("single-shot", modified(2, single_remaining_us=None))


class TestBackstop(unittest.TestCase):
    def test_units64_post_interval_does_not_identify_the_failure(self):
        # Only the c->d deltas come from units64. Earlier stamps are synthetic.
        def at(index, mono, boot_delta=0, wall_delta=0, raw_delta=0):
            return modified(
                index,
                mono_ns=mono,
                boot_ns=mono + boot_delta,
                wall_ns=100 * rate.NS + mono + wall_delta,
                raw_ns=mono + raw_delta,
            )[index]

        c = at(2, rate.NS)
        d = at(3, rate.NS + 1_124_772_853, 650, -2050, 3150)
        b = at(1, rate.NS - 140 * rate.MS, -500_000)
        # BOOTTIME reaches 1.3 s 650 ns before MONOTONIC does.
        first = d.reading.boot_ns - rate.TTL
        inside = (at(0, first + 1), b, c, d)
        self.assertTrue(check(inside, now=d.reading.boot_ns).unresolved)
        reject("expired", inside, now=d.reading.boot_ns + 1)
        for a, reason in (
            (at(0, first), "interval-expired"),
            (at(0, rate.NS - 165 * rate.MS, -999_500), "gap-or-suspend"),
        ):
            for left, right in ((a, b), (b, c), (c, d)):
                rate.continuity(left.reading, right.reading)
            reject(reason, (a, b, c, d), now=d.reading.boot_ns)

    def test_missing_or_slow_sample(self):
        for i in range(4):
            self.assertTrue(check(modified(i, span_ns=499_999)).unresolved)
            for span in (None, False, -1, 500_000, 673_401):
                reject("read-span", modified(i, span_ns=span))

    def test_stale_sync_after_rate_return_or_orderly_exit(self):
        for confirmed in (False, True):
            speed = rate.Rate(10020, 0) if confirmed else BASE.rate
            before = tuple(
                replace(
                    row,
                    reading=replace(
                        row.reading,
                        rate=speed,
                        state=0,
                        status=0,
                        maxerror_us=1_607_652,
                    ),
                )
                for row in NOMINAL[:2]
            )
            self.assertTrue(
                check((*before, *NOMINAL[2:]), confirmed=confirmed).unresolved
            )
            for index in (2, 3):
                for state, status, error, reason in (
                    (0, 0, 1_609_152, "stale-kernel-sync"),
                    (0, 0x40, 16_000_000, "stale-kernel-sync"),
                    (5, 0, 16_000_000, "stale-kernel-sync"),
                    (5, 0x2040, 16_000_000, "stale-kernel-sync"),
                    (5, 0x40, 1_539_894, "stale-timedated-sync"),
                    (5, 0x40, 15_999_999, "stale-timedated-sync"),
                ):
                    after = modified(
                        index, state=state, status=status, maxerror_us=error
                    )[2:]
                    reject(reason, (*before, *after), confirmed=confirmed)

    def test_status_matches_saved_units(self):
        rows = tuple(
            replace(row, reading=replace(row.reading, status=0x2040)) for row in NOMINAL
        )
        for status in (None, 0, True, 0x2040, 0x2041):
            with self.subTest(status=status):
                base = replace(BASE, status=status)
                if status != 0x2040:
                    with self.assertRaisesRegex(rate.Blocked, "baseline-status"):
                        review(
                            base, GUARD, rows, write_confirmed=False, now_boot_ns=NOW
                        )
                    continue
                result = review(
                    base, GUARD, rows, write_confirmed=False, now_boot_ns=NOW
                )
                self.assertTrue(result.unresolved)
                self.assertFalse(
                    result.synchronized or result.gpu_ok or result.full_rollback
                )

    test_temporary_only = staticmethod(case_temporary_only)
    test_failed_stop_phase_queues = staticmethod(case_failed_stop_phase_queues)
    test_counterexample_no_write = staticmethod(case_counterexample_no_write)
    test_authorized_readback_trace_only = staticmethod(
        case_authorized_readback_trace_only
    )
    test_delayed_restart_and_competing_writer = staticmethod(
        case_delayed_restart_and_competing_writer
    )
    test_scope_and_expiry = staticmethod(case_scope_and_expiry)
    test_same_observables_are_not_proof = staticmethod(
        case_same_observables_are_not_proof
    )
    test_late_answer_after_safe_first_response = staticmethod(
        case_late_answer_after_safe_first_response
    )
    test_interrupted_chronyd_initialisation = staticmethod(
        case_interrupted_chronyd_initialisation
    )
