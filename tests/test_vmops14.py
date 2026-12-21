"""Synthetic POLICY2 cutoffs for the offline reader. No live operations."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gb202_maintenance_read import NEXT, Source, WAITER, WHEN, check
from test_vmqueue111 import _schedule


def snapshot(*, running=False, **options):
    source = Source()
    header = "Id=apt-daily-upgrade.timer\n"
    raw = _schedule(modes=("active", "active" if running else "inactive"), **options)
    before, after = raw.split(header)
    # A stale installer time falls inside the window. Metadata is due 450 s
    # after entry and the installer is nominally due 90 s after entry.
    after = after.replace(NEXT, "Sat 2026-12-19 06:54:00 MSK", 1)
    source.raw = before + header + "UnitFileState=disabled\nPersistent=no\n" + after
    return source


class PolicyWindowTests(unittest.TestCase):
    def rejected(self, source, stage, end):
        first = {}
        with self.assertRaises(RuntimeError):
            check(end, source, first)
        self.assertEqual(first["stage"], stage)

    def test_only_live_schedule_counts(self):
        entry = WHEN - 450
        for horizon in (300, 304):
            with self.subTest(horizon=horizon):
                seen = check(entry + horizon, snapshot(), {})
                self.assertIsNone(seen["apt-daily-upgrade.timer"][0])
                self.assertEqual(seen["apt-daily.timer"][0], WHEN)
        for horizon in (450, 600):
            with self.subTest(horizon=horizon):
                self.rejected(snapshot(), "schedule.parse", entry + horizon)

    def test_disabled_but_running_still_competes(self):
        self.rejected(snapshot(running=True), "schedule.parse", WHEN - 150)

    def test_disable_does_not_cancel_service_or_lock_waiter(self):
        self.rejected(snapshot(service_jobs=("", "start")), "schedule.parse", WHEN - 150)
        source = snapshot()
        source.rows = WAITER
        self.rejected(source, "table.busy", WHEN - 150)

    def test_metadata_cannot_borrow_the_installer_exception(self):
        source = snapshot()
        source.raw = source.raw.replace(
            "ActiveState=active\nSubState=waiting",
            "ActiveState=inactive\nSubState=dead\nUnitFileState=disabled\nPersistent=no",
            1,
        )
        self.rejected(source, "schedule.parse", WHEN - 150)


if __name__ == "__main__":
    unittest.main()
