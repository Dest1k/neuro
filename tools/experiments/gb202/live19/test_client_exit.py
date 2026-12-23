"""Local child processes only. No requests, gateway or devices."""
from pathlib import Path
import os
import select
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client_exit import wait_client


class ClientExit(unittest.TestCase):
    def test_return_status_and_reaping(self):
        for status in (0, 7):
            with subprocess.Popen([sys.executable, "-IBS", "-c", f"raise SystemExit({status})"]) as p:
                self.assertEqual(wait_client(p, time.monotonic_ns() + 10**9, time.monotonic_ns), status)
                self.assertEqual(p.returncode, status)
                if os.name == "posix":
                    with self.assertRaises(ChildProcessError):
                        os.waitpid(p.pid, os.WNOHANG)

    def test_timeout_does_not_reap_a_live_child(self):
        with subprocess.Popen([sys.executable, "-IBS", "-c", "input()"], stdin=subprocess.PIPE) as p:
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    wait_client(p, time.monotonic_ns() + 10**7, time.monotonic_ns)
                self.assertIsNone(p.poll())
            finally:
                p.communicate(b"stop\n", timeout=2)

    def test_no_wait_if_expired(self):
        proc = Mock()
        with patch("os.pidfd_open", create=True) as opened, self.assertRaises(subprocess.TimeoutExpired):
            wait_client(proc, 2, lambda: 2)
        opened.assert_not_called()
        proc.wait.assert_not_called()

    def test_fallback_has_only_the_original_remaining_time(self):
        proc = Mock()
        proc.wait.return_value = 5
        for deadline, budget in ((10**9, .7), (200_000_000, .1)):
            clock = iter((0, 0, 100_000_000, 110_000_000)).__next__
            with patch("os.pidfd_open", create=True, side_effect=OSError):
                self.assertEqual(wait_client(proc, deadline, clock), 5)
            proc.wait.assert_called_with(timeout=budget)

    @unittest.skipUnless(hasattr(select, "poll"), "requires poll")
    def test_event_is_not_a_substitute_for_status_or_deadline(self):
        proc = Mock()
        for events, fault in (([], subprocess.TimeoutExpired), ([(9, select.POLLERR)], RuntimeError),
                              ([(9, select.POLLIN)], subprocess.TimeoutExpired)):
            with patch("os.pidfd_open", create=True, return_value=9), patch("os.close") as close, \
                    patch("select.poll") as poll:
                poll.return_value.poll.return_value = events
                with self.assertRaises(fault):
                    wait_client(proc, 60, iter((0, 10, 20, 60)).__next__)
                close.assert_called_once_with(9)
        proc.wait.assert_called_once_with(timeout=0)


if __name__ == "__main__":
    unittest.main()
