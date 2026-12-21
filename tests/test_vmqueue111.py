"""MAINTREAD1 managed timer observations using the existing synthetic Source.

Each check observes one instant. A timer masked now cannot prove that
the whole maintenance window is quiet. These cases only distinguish a
controlled pair (masked timer, idle service, no competing lock/reboot) from a
still-automatic timer and from real service, lock, or reboot work.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gb202_maintenance_read import LAST, NEXT, Source, WAITER, WHEN, check

AFTER_NEXT = "Sun 2026-12-20 07:00:00 MSK"
MODES = {
    "masked": ("masked", "inactive", "dead"),
    "active": ("loaded", "active", "waiting"),
    "inactive": ("loaded", "inactive", "dead"),
    "masked-active": ("masked", "active", "waiting"),
}


def _schedule(
    *,
    modes=("masked", "masked"),
    lasts=(LAST, LAST),
    services=(("inactive", "dead"), ("inactive", "dead")),
    timer_results=("success", "success"),
    timer_jobs=("", ""),
    service_jobs=("", ""),
):
    units = []
    for i, name in enumerate(("apt-daily", "apt-daily-upgrade")):
        load, active, sub = MODES[modes[i]]
        units.append(
            f"Id={name}.timer\nLoadState={load}\nActiveState={active}\nSubState={sub}\n"
            f"Result={timer_results[i]}\nNextElapseUSecRealtime={NEXT}\n"
            f"LastTriggerUSec={lasts[i]}\nJob={timer_jobs[i]}"
        )
        service_active, service_sub = services[i]
        units.append(
            f"Id={name}.service\nLoadState=loaded\nActiveState={service_active}\n"
            f"SubState={service_sub}\nResult=success\nJob={service_jobs[i]}"
        )
    return "\n\n".join(units) + "\n"


class ManagedTimerTests(unittest.TestCase):
    def make(self, **kwargs):
        source = Source()
        source.raw = _schedule(**kwargs)
        return source

    def accepted(self, source):
        first = {}
        check(WHEN - 1, source, first)
        self.assertEqual(first, {})

    def failed(self, source, stage, number=None, line=None, end=WHEN - 1):
        first = {}
        with self.assertRaises((RuntimeError, ValueError, OSError)) as caught:
            check(end, source, first)
        self.assertIs(first["error"], caught.exception)
        self.assertEqual(
            (first["stage"], first["number"], first["line"]), (stage, number, line)
        )
        return first

    def test_masked_timer_ignores_order_of_old_timestamps(self):
        for last in (LAST, NEXT, AFTER_NEXT):
            with self.subTest(last=last):
                self.accepted(self.make(lasts=(last, last)))

    def test_masked_timer_past_horizon_with_no_next_time(self):
        source = self.make(lasts=(LAST, ""))
        source.raw = source.raw.replace(f"NextElapseUSecRealtime={NEXT}\n", "")
        first = {}
        self.assertEqual(
            check(WHEN + 600, source, first),
            {"apt-daily.timer": (None, LAST), "apt-daily-upgrade.timer": (None, None)},
        )
        self.assertEqual(first, {})
        self.failed(self.make(lasts=(LAST[:-1], LAST)), "schedule.parse")

    def test_automatic_timer_keeps_time_rules(self):
        self.failed(
            self.make(modes=("active", "active"), lasts=(LAST, NEXT)),
            "schedule.parse",
        )
        self.failed(
            self.make(modes=("active", "active")),
            "schedule.parse",
            end=WHEN,
        )

    def test_mixed_controlled_and_automatic(self):
        for modes in (("masked", "active"), ("active", "masked")):
            with self.subTest(modes=modes):
                self.failed(self.make(modes=modes), "schedule.parse", end=WHEN)
                self.accepted(self.make(modes=modes))
        self.accepted(
            self.make(modes=("masked", "active"), lasts=(AFTER_NEXT, LAST))
        )
        self.failed(
            self.make(modes=("masked", "active"), lasts=(LAST, NEXT)),
            "schedule.parse",
        )

    def test_inactive_or_invalid_masked_timer_is_not_protected(self):
        for replacement in ("", "LoadState=error\n"):
            source = self.make()
            source.raw = source.raw.replace("LoadState=masked\n", replacement, 1)
            self.failed(source, "schedule.parse")
        for kwargs in (
            {"modes": ("inactive", "masked")},
            {"modes": ("masked-active", "masked")},
            {"timer_results": ("failed", "success")},
            {"timer_jobs": ("start", "")},
        ):
            with self.subTest(kwargs=kwargs):
                self.failed(self.make(**kwargs), "schedule.parse")

    def test_disabled_installer_keeps_metadata_timer_independent(self):
        source = self.make(modes=("active", "inactive"), lasts=(LAST, ""))
        header = "Id=apt-daily-upgrade.timer\n"
        source.raw = source.raw.replace(header, header + "UnitFileState=disabled\nPersistent=no\n")
        source.raw = source.raw.replace(
            f"NextElapseUSecRealtime={NEXT}\nLastTriggerUSec=\n",
            "NextElapseUSecRealtime=\nLastTriggerUSec=\n",
        )
        self.assertEqual(
            check(WHEN - 1, source, {}),
            {"apt-daily.timer": (WHEN, LAST), "apt-daily-upgrade.timer": (None, None)},
        )
        self.failed(source, "schedule.parse", end=WHEN)
        for key, value in (
            ("Persistent=no", "Persistent=yes"),
            ("UnitFileState=disabled", "UnitFileState=enabled"),
            ("LoadState=loaded\n", ""),
            ("Job=\n", "Job=start\n"),
        ):
            with self.subTest(key=key):
                other = Source()
                before, after = source.raw.split(header)
                other.raw = before + header + after.replace(key, value, 1)
                self.failed(other, "schedule.parse")

    def test_controlled_timers_still_see_service_work(self):
        for kwargs in (
            {"services": (("activating", "waiting"), ("inactive", "dead"))},
            {"services": (("inactive", "dead"), ("active", "running"))},
            {"service_jobs": ("start", "")},
        ):
            with self.subTest(kwargs=kwargs):
                self.failed(self.make(**kwargs), "schedule.parse")

    def test_controlled_timers_still_see_lock_competition(self):
        source = self.make()
        source.rows = WAITER
        self.failed(source, "table.busy", 6, 1)

    def test_controlled_timers_still_see_required_reboot(self):
        source = self.make()
        source.reboot = True
        self.failed(source, "reboot")


if __name__ == "__main__":
    unittest.main()
