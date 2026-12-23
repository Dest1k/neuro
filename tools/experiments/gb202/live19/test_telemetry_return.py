"""Offline recovery, including busy service and a rollover to a new daily file."""
import datetime as dt
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from telemetry_return import complete, once


class ReturnTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime.now(dt.timezone.utc)
        self.after = self.now - dt.timedelta(minutes=1)
        self.good = dict(schema=1, collected_at_utc=self.now.isoformat(), missing=[],
                         vm=["ok"], clock=["remote"], miner={"srb_state": "paused"},
                         xid_journal_ok=True, xid=["observed"],
                         vllm={'vllm:num_requests_running{engine="0"}': "1",
                               'vllm:num_requests_waiting{engine="0"}': "2"},
                         gpu=[f"{i},1,2,3,4,5,6,7,8,0,[N/A],[N/A]" for i in range(4)])

    def test_complete_even_with_work_or_faults(self):
        self.assertTrue(complete(self.good, self.after, self.now))
        self.assertFalse(complete(self.good, self.now, self.now))
        for seconds in (-46, 1):
            t = self.now + dt.timedelta(seconds=seconds)
            self.assertFalse(complete(dict(self.good, collected_at_utc=t.isoformat()),
                                      self.after, self.now))

    def test_partial(self):
        cards = self.good["gpu"]
        for patch in (dict(ssh_exit=255), dict(poll_error="timeout"), dict(vm=[]),
                      dict(missing=["net"]), dict(miner={}), dict(xid_journal_ok=False),
                      dict(gpu=cards[:3]), dict(gpu=cards[:3]+cards[:1]),
                      dict(gpu=cards[:3]+["3,1,2,3,4,5,6,7,nan"]), dict(vllm={})):
            with self.subTest(patch=patch):
                self.assertFalse(complete(dict(self.good, **patch), self.after, self.now))

    @unittest.skipUnless(shutil.which("inotifywait"), "needs the local file event tool")
    def test_once_on_rotation_or_already_restored(self):
        for recovered in (False, True):
            with tempfile.TemporaryDirectory() as root:
                file = Path(root) / "next.sqlite3-wal"
                calls = []
                def read(now):
                    if recovered or file.exists():
                        return self.good
                    file.write_bytes(b"first")
                    file.write_bytes(b"second")
                    return None
                once(root, self.after, read, calls.append)
                self.assertEqual(calls, [self.now.isoformat()])

    @unittest.skipUnless(shutil.which("inotifywait"), "needs the local file event tool")
    def test_unknown_outcome_is_not_retried(self):
        calls = []
        def notify(stamp):
            calls.append(stamp)
            raise TimeoutError
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(TimeoutError):
            once(folder, self.after, lambda now: self.good, notify)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
