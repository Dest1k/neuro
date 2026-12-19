"""Only synthetic regular files. No system cgroups or actual event waits."""

import select
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.clock_thaw28 import observe_once


class ThawTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.group = Path(tmp.name) / "test"
        self.group.mkdir()
        self.state(1)

    def state(self, value, populated=1):
        (self.group / "cgroup.freeze").write_text(f"{value}\n")
        (self.group / "cgroup.events").write_text(
            f"populated {populated}\nfrozen {value}\n"
        )

    def test_immediate(self):
        self.state(0)
        record = {}
        with patch("tools.clock_thaw28.select.poll") as new:
            observe_once(self.group, record, 200)
            new.assert_not_called()
        self.assertNotIn("signal", record)

    def notify(self, callback, mask=select.POLLPRI | select.POLLERR):
        record = {}
        with patch("tools.clock_thaw28.select.poll") as new:
            obj = new.return_value

            def deliver(ms):
                self.assertEqual(ms, 200)
                callback()
                return [(obj.register.call_args.args[0], mask)] if mask else []

            obj.poll.side_effect = deliver
            observe_once(self.group, record, 200)
            obj.poll.assert_called_once_with(200)
        return record

    def test_late_refusal_does_not_publish(self):
        record = {}
        with self.assertRaises(AssertionError):
            observe_once(self.group, record, 0)
        self.assertEqual(record, {})

    def test_one_change(self):
        r = self.notify(lambda: self.state(0))
        self.assertEqual(
            (r["first"], r["final"], r["populated"], r["freeze"]), (1, 0, 1, 0)
        )

    def test_missing_or_unrelated(self):
        for mask in (0, select.POLLERR, select.POLLHUP | select.POLLPRI, select.POLLIN):
            self.state(1)
            with self.assertRaises(AssertionError):
                self.notify(lambda: self.state(0), mask)

    def test_unchanged_or_empty(self):
        with self.assertRaises(AssertionError):
            self.notify(lambda: None)
        with self.assertRaises(AssertionError):
            self.notify(lambda: self.state(0, 0))

    def test_disagree(self):
        (self.group / "cgroup.freeze").write_text("0\n")
        with self.assertRaises(AssertionError):
            observe_once(self.group, {}, 0)

    def test_replaced(self):
        def replace():
            self.state(0)
            self.group.rename(self.group.parent / "previous")
            self.group.mkdir()
            self.state(0)

        with self.assertRaises(AssertionError):
            self.notify(replace)
