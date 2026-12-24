# SPDX-License-Identifier: MIT
"""In-memory checks only. Operator templates are parsed as data, never run."""
import ast
from hashlib import sha256
import lzma
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import package278 as pkg


ROOT = os.getenv("WINDOW238_PAIR266_B")
IMAGE = (b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x03\x00\x3e\x00\x01\x00\x00\x00"
         + bytes(28) + b"\x40\x00" + bytes(10) + b"synthetic fixture")
CHECK = "package/check278"
MANIFEST = "package/SHA256SUMS"


def digest(raw):
    return sha256(raw).hexdigest()


class Inventory(unittest.TestCase):
    def test_bad_reader(self):
        for bad in (None, b"", bytearray(IMAGE), IMAGE[:63], b"bad!" + IMAGE[4:],
                    IMAGE[:4] + b"\x01" + IMAGE[5:], IMAGE[:16] + b"\x02" + IMAGE[17:],
                    IMAGE[:18] + b"\xb7" + IMAGE[19:], IMAGE[:52] + bytes(12),
                    IMAGE + bytes(16 << 20)):
            with self.assertRaisesRegex(ValueError, "reader image"):
                pkg.build({}, bad)

    def test_synthetic_prefix_and_untrusted_script(self):
        files = {k: b"pass\n" for k in pkg._W32}
        files["package/z.py"] = b"fixture"
        files["package/live19_miner"] = b"stock"
        prefix = (f"{digest(b'fixture')}  z.py\n{digest(b'stock')}  live19_miner\n").encode()
        files[MANIFEST] = prefix
        with patch.dict(pkg._W32, {MANIFEST: digest(prefix)}):
            manifest = pkg._manifest(files, IMAGE, built=False)
            self.assertEqual(manifest, prefix + f"{digest(IMAGE)}  check278\n".encode())
            with self.assertRaisesRegex(ValueError, "W32 helper"):
                pkg.build(files, IMAGE)
            for name in ("package/extra.py", "package/../z.py", "package/other/z.py",
                         "package/z.py", MANIFEST, CHECK, "other.py"):
                with self.assertRaises(ValueError):
                    pkg._manifest({**files, name: b"other"}, IMAGE, built=False)


def literal(text, name):
    line, = (s for s in text.splitlines() if s.startswith(name + "="))
    return ast.literal_eval(line.split("=", 1)[1])


def mode_chain(text, variable, miner, *, create=False):
    # Inspect the two conditional expressions, including the fallback for
    # non-executable dependencies, without calling a placement function.
    regular = 0 if create else 0o100000
    chain, = (n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.IfExp)
              and isinstance(n.body, ast.Constant) and n.body.value == regular | 0o700)
    expected = (f"{regular | 0o700} if {variable} == 'check278' else "
                f"{regular | 0o750} if {variable} == {miner} else {regular | 0o640}")
    return ast.dump(chain) == ast.dump(ast.parse(expected, mode="eval").body)


@unittest.skipUnless(ROOT, "provide the sealed B kit via WINDOW238_PAIR266_B")
class SealedB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(ROOT)
        paths = list((root / "package").iterdir()) + [root / k for k in pkg._W32 if k != MANIFEST]
        cls.raw = {p.relative_to(root).as_posix(): p.read_bytes() for p in paths}
        cls.source = (root / "session81.py").read_text()
        cls.worker = literal((root / "build81.py").read_text(), "FILES259")["release/worker25.py"]
        cls.kit = pkg.build(dict(cls.raw), IMAGE)

    def test_pin_chain(self):
        self.assertEqual(self.kit.keys(), self.raw.keys() | {CHECK})
        self.assertEqual(self.kit[CHECK], IMAGE)
        for name in self.raw.keys() - pkg._W32.keys():
            self.assertTrue(self.raw[name] == self.kit[name])
        self.assertEqual(self.kit[MANIFEST], self.raw[MANIFEST] + f"{digest(IMAGE)}  check278\n".encode())
        bound = pkg.session(self.source, self.kit)
        worker = pkg.worker(self.worker, self.kit)
        for name, old in pkg._W32.items():
            self.assertEqual(bound.count(digest(self.kit[name])), 1)
            self.assertEqual(bound.count(old), 0)
        self.assertEqual(bound.count(digest(self.worker.encode())), 1)
        for source in (worker, self.kit["replay26.py"].decode()):
            self.assertEqual(source.count(digest(self.kit[MANIFEST])), 1)
        self.assertTrue("entries.get('check278') == " + repr(digest(IMAGE)) in worker)
        self.assertTrue(f"member.st_size == {len(IMAGE)}" in worker)
        self.assertTrue("stat.S_IMODE(member.st_mode) == 0o700" in worker)
        with self.assertRaises(ValueError):
            pkg.worker(worker, self.kit)
        with self.assertRaises(ValueError):
            pkg.session(bound, self.kit)

    def test_placement_and_retirement(self):
        delivery = self.kit["delivery83.py"].decode()
        retire = self.kit["retire83.py"].decode()
        # _BODY contains a literal guest program appended to a DATA_KEYS header.
        assign, = (n for n in ast.parse(delivery).body if isinstance(n, ast.Assign)
                   and n.targets[0].id == "_BODY")
        guest = ast.literal_eval(assign.value.right)
        spec = repr([len(IMAGE), digest(IMAGE)])
        self.assertTrue(f'spec.get("check278") == {spec}' in guest)
        self.assertTrue(f'spec.get("check278") == {spec}' in retire)
        self.assertTrue('"SHA256SUMS", ELF, "check278", *(' in delivery)
        self.assertTrue("[.]py|live19_miner|check278|SHA256SUMS" in retire)
        self.assertTrue(mode_chain(guest, "name", "'live19_miner'", create=True))
        self.assertTrue(mode_chain(guest, "name", "'live19_miner'"))
        self.assertTrue(mode_chain(delivery, "name", "ELF"))
        self.assertTrue(mode_chain(retire, "leaf", "'live19_miner'"))

    def test_wire_order(self):
        data = {k[8:]: v for k, v in self.kit.items() if k.startswith("package/")}
        order = sorted(data)
        raw = b"".join(data[n] for n in order)
        packed = lzma.compress(raw, format=lzma.FORMAT_XZ, preset=3)
        parts = [packed[i:i+600000] for i in range(0, len(packed), 600000)]
        unpacker = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=64 << 20)
        result = b"".join(unpacker.decompress(p) for p in parts)
        self.assertTrue(unpacker.eof and not unpacker.unused_data)
        at = 0
        for name in order:
            end = at + len(data[name])
            self.assertTrue(digest(data[name]) == digest(result[at:end]))
            at = end
        self.assertEqual(at, len(result))

    def test_mutation(self):
        for key in (*pkg._W32, "package/live19_miner", "package/observer.py", CHECK):
            changed = dict(self.kit)
            changed[key] += b" "
            with self.assertRaises(ValueError):
                pkg.session(self.source, changed)
            with self.assertRaises(ValueError):
                pkg.worker(self.worker, changed)
        with self.assertRaises(ValueError):
            pkg.build(self.kit, IMAGE)
        with self.assertRaises(ValueError):
            pkg.session(self.source, pkg.build(self.raw, IMAGE + b"x") | {CHECK: IMAGE})


if __name__ == "__main__":
    unittest.main()
