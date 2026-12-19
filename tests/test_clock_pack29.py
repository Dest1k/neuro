"""Private temporary directories only, with synthetic flat files and verification stubs."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import clock_pack29 as p


class PackTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name) / "test"
        self.ticket = "a" * 32
        self.temp = p.pending(self.root, self.ticket)
        self.owner = os.geteuid()
        self.files = {"receipt": b"unique", "part-1": b"abc", "part-2": b"contents"}
        self.spec, self.data = p.encode(self.files)

    def put(self):
        return p.place(self.root, self.ticket, self.owner, self.spec, self.data)

    def test_round_trip(self):
        identity = self.put()
        with p.checked(self.root, self.owner, self.spec, identity):
            self.assertEqual(
                {f.name: f.read_bytes() for f in self.root.iterdir()}, self.files
            )
            with self.assertRaises(BlockingIOError):
                p.remove_checked(self.root, self.owner, self.spec, identity)
        p.remove_checked(self.root, self.owner, self.spec, identity)
        self.assertFalse(self.root.exists())

    def test_partial_or_changed_input(self):
        for bad in (
            b"",
            self.data[:-1],
            self.data[1:],
            b"B" + self.data[1:],
            self.data + b"xxxx",
        ):
            with self.assertRaises(ValueError):
                p.place(self.root, self.ticket, self.owner, self.spec, bad)
            self.assertFalse(self.root.exists() or self.temp.exists())

    def test_names_and_size(self):
        for name in ("/x", "../x", ".", "..", "a/b", "a\n", ""):
            with self.assertRaises(ValueError):
                p.encode({name: b"x"})
        with self.assertRaises(ValueError):
            p.encode({"big": b"x" * 620001})

    def test_partial_write(self):
        for n in range(1, len(self.files) + 2):
            with (
                patch.object(
                    p.os, "fsync", side_effect=[None] * (n - 1) + [OSError(), None]
                ),
                self.assertRaises(OSError),
            ):
                self.put()
            self.assertEqual(list(self.root.parent.iterdir()), [])

    def test_no_replace(self):
        self.root.mkdir()
        with self.assertRaises(ValueError):
            self.put()
        self.assertEqual(list(self.root.iterdir()), [])
        self.root.rmdir()
        publish = p._publish

        def conflict(source, target):
            target.mkdir()
            publish(source, target)

        with patch.object(p, "_publish", conflict), self.assertRaises(OSError):
            self.put()
        self.assertTrue(self.root.is_dir())
        self.assertFalse(self.temp.exists())

    def test_cleanup_refuses_unknown(self):
        identity = self.put()
        leaf = self.root / "unknown"
        leaf.write_bytes(b"foreign")
        with self.assertRaises(ValueError):
            p.remove_checked(self.root, self.owner, self.spec, identity)
        self.assertEqual(leaf.read_bytes(), b"foreign")
        leaf.unlink()
        for bad in ([1, -1], []):
            with self.assertRaises(ValueError):
                p.remove_checked(self.root, self.owner, self.spec, bad)
        self.assertEqual(len(list(self.root.iterdir())), len(self.spec))

    def test_cleanup_refuses_corruption(self):
        self.put()
        leaf = self.root / "part-2"
        leaf.write_bytes(b"Contents")
        with self.assertRaises(ValueError):
            p.remove_checked(self.root, self.owner, self.spec)
        self.assertEqual(leaf.read_bytes(), b"Contents")
        self.assertTrue((self.root / "receipt").exists())

    def test_links(self):
        self.put()
        leaf = self.root / "part-1"
        link = self.root.parent / "foreign"
        os.link(leaf, link)
        with self.assertRaises(ValueError):
            p.remove_checked(self.root, self.owner, self.spec)
        leaf.unlink()
        leaf.symlink_to(link)
        with self.assertRaises(ValueError):
            p.remove_checked(self.root, self.owner, self.spec)
        self.assertEqual(link.read_bytes(), b"abc")

    def test_replaced_during_failure(self):
        def replace(*_):
            path = self.temp / "part-1"
            path.rename(self.temp.parent / "old")
            path.write_bytes(b"foreign")
            raise OSError()

        with patch.object(p, "_publish", replace), self.assertRaises(ValueError):
            self.put()
        self.assertEqual((self.temp / "part-1").read_bytes(), b"foreign")

    def test_verified(self):
        def fail(*_):
            raise RuntimeError("never log the underlying exception")

        class Package:
            def preflight(self):
                return {"old_verified": True}

        stub = {
            "load": dict,
            "payload": lambda: None,
            "verify_environment": lambda: {"access": True},
            "idle": lambda: None,
            "package": Package,
            "demand": lambda: None,
            "clear26": lambda _: None,
        }
        self.assertEqual(p.verified(stub.copy(), {}), {"ok": True, "stage": "verified"})
        for fn, phase in (
            ("load", "expected"),
            ("payload", "payload"),
            ("verify_environment", "environment"),
            ("idle", "idle"),
            ("package", "package"),
            ("demand", "demand"),
            ("clear26", "demand"),
        ):
            self.assertEqual(
                p.verified({**stub, fn: fail}, {}), {"ok": False, "stage": phase}
            )
