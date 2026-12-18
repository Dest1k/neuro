"""One injected MAINTREAD1 observation per case. No VM, filesystem probes or clock."""

import errno
import os
import stat
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202.maintenance_read import check

LAST = "Fri 2026-12-18 07:10:00 MSK"
NEXT = "Sat 2026-12-19 07:00:00 MSK"
WHEN = 1797652800
FLOCK = b"1: FLOCK ADVISORY WRITE 7 0A:1B:301 0 EOF\n"
WAITER = b"2: -> OFDLCK ADVISORY READ -1 0a:1b:106 0 EOF\n"


def schedule():
    units = []
    for name in ("apt-daily", "apt-daily-upgrade"):
        units.extend(
            (
                (
                    f"Id={name}.timer\nActiveState=active\nSubState=waiting\nResult=success\n"
                    f"NextElapseUSecRealtime={NEXT}\nLastTriggerUSec={LAST}\nJob="
                ),
                f"Id={name}.service\nActiveState=inactive\nSubState=dead\nResult=success\nJob=",
            )
        )
    return "\n\n".join(units) + "\n"


class Source:
    def __init__(self):
        self.raw = schedule()
        self.rows = FLOCK
        self.complete = True
        self.eof = True
        self.reboot = False
        self.calls = []
        self.failure = {}
        self.after = {}

    def read(self, key, value):
        self.calls.append(key)
        if key in self.failure:
            raise self.failure[key]
        return value

    def snapshot(self):
        return self.read("schedule", (self.raw, self.complete))

    def stat(self, slot, *, follow_symlinks):
        if follow_symlinks is not False:
            raise AssertionError("unexpected link traversal")
        after = "table" in self.calls
        fields = {
            "st_ino": 100 + slot,
            "st_mode": stat.S_IFREG | 0o640,
            "st_dev": os.makedev(10, 27),
        }
        if after:
            fields.update(self.after.get(slot, {}))
        return self.read(
            ("after" if after else "before", slot), SimpleNamespace(**fields)
        )

    def table(self):
        return self.read("table", (self.rows, self.eof))

    def reboot_required(self):
        return self.read("reboot", self.reboot)


class MaintenanceReadTests(unittest.TestCase):
    def failed(self, source, stage, number=None, line=None, end=WHEN - 1, notify=None):
        first = {}
        with self.assertRaises((RuntimeError, ValueError, OSError)) as caught:
            check(end, source, first, notify)
        self.assertIs(first["error"], caught.exception)
        self.assertEqual(
            (first["stage"], first["number"], first["line"]), (stage, number, line)
        )
        return first

    def test_complete_table_and_stable_slots(self):
        for rows in (FLOCK, b"", b"1: POSIX ADVISORY READ 7 0a:1b:301 0 99\n"):
            with self.subTest(rows=rows):
                source = Source()
                source.rows = rows
                first = {}
                timers = check(WHEN - 1, source, first)
                self.assertEqual(
                    timers,
                    {
                        f"{name}.timer": (WHEN, LAST)
                        for name in ("apt-daily", "apt-daily-upgrade")
                    },
                )
                self.assertEqual(first, {})
                self.assertEqual(
                    source.calls,
                    [
                        "schedule",
                        *(("before", i) for i in range(1, 7)),
                        "table",
                        *(("after", i) for i in range(1, 7)),
                        "reboot",
                    ],
                )

    def test_bad_timer_metadata_stops_before_first_stat(self):
        for old, new in (
            (NEXT, "Xxx" + NEXT[3:]),
            (NEXT, "Sun" + NEXT[3:]),
            (LAST, "Fri 2026-12-"),
            (LAST, "Mon" + LAST[3:]),
            (LAST, "Sun 2026-12-20 07:00:00 MSK"),
            (LAST, NEXT),
            (LAST, "Fri 2026-02-31 07:00:00 MSK"),
            (NEXT, NEXT.replace("MSK", "UTC")),
            ("Job=", "Job=42\nJob="),
            ("Job=", "Job=  "),
            ("Job=", "Job=\n\rJob=42"),
            ("Job=", "Job=\n Job=42"),
        ):
            with self.subTest(new=new):
                source = Source()
                source.raw = source.raw.replace(old, new, 1)
                self.failed(source, "schedule.parse")
                self.assertEqual(source.calls, ["schedule"])

    def test_deadline_is_exclusive(self):
        for end in (WHEN, WHEN + 1, float("nan"), True):
            with self.subTest(end=end):
                source = Source()
                self.failed(source, "schedule.parse", end=end)
                self.assertEqual(source.calls, ["schedule"])

    def test_unrelated_flock_needs_whole_file(self):
        for extent in (b"0 99", b"1 EOF"):
            source = Source()
            source.rows = FLOCK.replace(b"0 EOF", extent)
            self.failed(source, "table.parse", line=1)
            self.assertEqual(source.calls[-1], "table")

    def test_different_enoent_sites_with_failing_reporter(self):
        for site, stage, number in (
            (("before", 6), "stat.before", 6),
            (("before", 2), "stat.before", 2),
            ("table", "table.read", None),
            (("after", 6), "stat.after", 6),
        ):
            with self.subTest(site=site):
                source = Source()
                primary = FileNotFoundError(errno.ENOENT, "injected")
                source.failure[site] = primary
                source.failure["reboot"] = PermissionError(errno.EACCES, "later")
                notices = []

                def broken(*args, notices=notices):
                    notices.append(args)
                    raise RuntimeError("secondary")

                first = self.failed(source, stage, number, notify=broken)
                self.assertIs(first["error"], primary)
                self.assertIs(first["diagnostic_failed"], True)
                self.assertEqual(first["errno"], errno.ENOENT)
                self.assertEqual(notices, [(stage, number, None, errno.ENOENT)])
                self.assertEqual(source.calls[-1], site)
                self.assertEqual(source.calls.count(site), 1)

    def test_broken_errno_cannot_hide_primary(self):
        class Broken(RuntimeError):
            @property
            def errno(self):
                raise ValueError("unavailable")

        source = Source()
        source.failure["table"] = Broken()
        first = self.failed(source, "table.read")
        self.assertIs(first["error"], source.failure["table"])
        self.assertIsNone(first["errno"])

    def test_incomplete_streams_and_unknown_reboot(self):
        for attr, value, stage in (
            ("complete", 1, "schedule.read"),
            ("raw", schedule().rstrip(), "schedule.read"),
            ("eof", False, "table.read"),
            ("eof", 1, "table.read"),
            ("reboot", 0, "reboot"),
            ("reboot", None, "reboot"),
        ):
            with self.subTest(attr=attr, value=value):
                source = Source()
                setattr(source, attr, value)
                self.failed(source, stage)

    def test_waiter_and_partial_line_have_distinct_locations(self):
        source = Source()
        source.rows += WAITER[:-1]
        self.failed(source, "table.parse", line=2)
        source = Source()
        source.rows += WAITER + b"bad"
        self.failed(source, "table.busy", number=6, line=2)
        self.assertEqual(source.calls.count("table"), 1)

    def test_per_slot_identity_and_type(self):
        for changed, stage, slot in (
            ({2: {"st_ino": 105}, 5: {"st_ino": 102}}, "identity.changed", 2),
            ({6: {"st_dev": os.makedev(11, 27)}}, "identity.changed", 6),
            ({6: {"st_mode": stat.S_IFLNK}}, "identity.after", 6),
        ):
            source = Source()
            source.after = changed
            self.failed(source, stage, slot)
            self.assertEqual(source.calls[-1], ("after", slot))


if __name__ == "__main__":
    unittest.main()
