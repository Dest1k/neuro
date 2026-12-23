"""Private temporary files only. No transport or disposal."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from archive_copy import checked_copy


class ArchiveCopy(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "copy"
        self.path.write_bytes(b"abc")
        self.path.chmod(0o600)
        os.utime(self.path, ns=(1, 2000000000))
        self.st = self.path.lstat()
        self.digest = hashlib.sha256(b"abc").hexdigest()

    def test_atime(self):
        self.assertEqual(checked_copy(self.path, self.st, self.digest), self.digest)
        self.assertEqual(checked_copy(self.path, self.st, self.digest), self.digest)

    def test_replaced_same_content(self):
        new = self.path.with_name("new")
        new.write_bytes(b"abc")
        new.chmod(0o600)
        new.replace(self.path)
        with self.assertRaises(ValueError):
            checked_copy(self.path, self.st, self.digest)

    def test_wrong_digest(self):
        with self.assertRaises(ValueError):
            checked_copy(self.path, self.st, "0" * 64)

    def test_metadata(self):
        self.path.chmod(0o640)
        with self.assertRaises(ValueError):
            checked_copy(self.path, self.st, self.digest)

    def test_extra_link(self):
        os.link(self.path, self.path.with_name("link"))
        with self.assertRaises(ValueError):
            checked_copy(self.path, self.path.lstat(), self.digest)


if __name__ == "__main__":
    unittest.main()
