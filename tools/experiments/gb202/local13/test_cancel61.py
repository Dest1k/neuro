"""PAIR8 isolated edge fixture, as in pair8/check.py. Never load the guest module."""
from pathlib import Path
import hashlib
import runpy
import sys
import unittest
from types import SimpleNamespace
fixture, guest = map(Path, sys.argv[1:])
assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
assert hashlib.sha256(fixture.read_bytes()).hexdigest()=="865ac728a9eca440ecf26aabc5af917f4ddedc0d831d5dc675ddbd1e86549e62"
src = guest.read_bytes()
assert hashlib.sha256(src).hexdigest()=="1efc37930011fedf6ec1d84b69cefc253389cdfc2119f87453fcfd6172cae95a"
match = b"def active_local(n,plan):\n window8(n)\n"
assert src.count(match)==1
pinned = src.replace(match, b"def active_local(n,plan):\n")
base = runpy.run_path(str(fixture))
class Cancel(base["Edges"]):
    code = base["extract"](SimpleNamespace(read_bytes=lambda: pinned))

    def test_cancel_before_t(self):
        self.fs["test.cancel"] = b""
        with self.assertRaisesRegex(RuntimeError,"cancelled"):
            self.launch("t")
        self.assertEqual(self.spawns,[])

    def test_cancel_before_c(self):
        self.clear_t()
        self.fs["test.cancel"] = b""
        with self.assertRaisesRegex(RuntimeError,"cancelled"):
            self.launch("c")
        self.assertEqual(self.spawns,["t"])

    def test_cancel_at_last_c_drain(self):
        self.clear_t()
        def cancel(count):
            if count == 7:
                self.fs["test.cancel"] = b""
        self.on_drain = cancel
        with self.assertRaisesRegex(RuntimeError,"lost|cancelled"):
            self.launch("c")
        self.assertEqual(self.spawns,["t"])

if __name__=="__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
