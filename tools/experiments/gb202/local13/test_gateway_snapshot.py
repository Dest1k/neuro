"""Exercise only the embedded archive comparison with synthetic files.

Pass a trusted, read-only PAIR9 guest as the sole argument. Never import it.
"""
import ast
import hashlib
import json
from pathlib import Path
import runpy
import sys
import unittest
from types import SimpleNamespace


def function(tree, name):
    node, = [n for n in tree.body if getattr(n, "name", None) == name]
    return node


def comparison(embedded):
    code = function(ast.parse(embedded), "code")
    # Only the manifest load through the original file/profile assertion.
    body = code.body[3:-1]
    assert isinstance(body[-1], ast.Assert) and "profile.saved" in ast.unparse(body[-1])
    return compile(ast.Module(body, type_ignores=[]), "<archive comparison>", "exec")


def calls(tree, parent, target):
    return any(isinstance(n, ast.Call) and ast.unparse(n.func) == target
               for n in ast.walk(function(tree, parent)))


@unittest.skipUnless(__name__ == "__main__", "requires a trusted local PAIR9 guest")
class GatewaySnapshot(unittest.TestCase):
    def setUp(self):
        self.archive = {f"file{i}": {"sha": str(i)} for i in range(51)}
        self.archive[gateway] = {"sha": api["LEGACY"]}
        self.files = {name: info["sha"] for name, info in self.archive.items()}
        self.files[gateway] = api["INSTALLED"]

    def evaluate(self, fragment, *, changed=False, profile=b"clean", duplicate=False):
        raw = json.dumps(self.archive).encode()
        if duplicate:
            raw = b'{"file1":{"sha":"1"},' + raw[1:]
        data = {Path("files.json"): raw, Path("profile.saved"): b"clean", "profile": profile}
        reads = []

        def file(path):
            def load():
                reads.append(path)
                return self.files[path]
            return SimpleNamespace(is_file=lambda: path in self.files, read_bytes=load)

        def digest(value):
            # Synthetic data carries symbolic file hashes. Exercise the
            # archive pin separately from the contents of the fixture.
            if value is raw:
                return "changed" if changed else api["ARCHIVE"]
            return value

        ac = SimpleNamespace(verify=data.__getitem__, p="profile")
        namespace = dict(ac=ac, w=Path("."), sha=digest, P=file, json=json,
                         read=lambda p: json.loads(ac.verify(p)))
        exec(fragment, namespace)
        return reads, json.loads(raw), namespace

    def test_exact_change(self):
        with self.assertRaises(AssertionError):
            self.evaluate(previous)
        reads, original, result = self.evaluate(candidate)
        self.assertCountEqual(reads, self.files)
        self.assertEqual(original, self.archive)
        self.assertEqual(result["archive"], original)
        self.assertEqual(result["saved"][gateway]["sha"], api["INSTALLED"])

    def test_legacy_rejected(self):
        self.files[gateway] = api["LEGACY"]
        self.evaluate(previous)
        with self.assertRaises(AssertionError):
            self.evaluate(candidate)

    def test_unrelated_gateway_rejected(self):
        self.files[gateway] = "unknown"
        with self.assertRaises(AssertionError):
            self.evaluate(candidate)

    def test_every_other_hash_still_checked(self):
        for name in self.files.keys() - {gateway}:
            with self.subTest(name=name), self.assertRaises(AssertionError):
                self.files[name] = api["INSTALLED"]
                try:
                    self.evaluate(candidate)
                finally:
                    self.files[name] = self.archive[name]["sha"]

    def test_missing_file(self):
        del self.files["file4"]
        with self.assertRaises(AssertionError):
            self.evaluate(candidate)

    def test_bad_archive(self):
        for change in (dict(changed=True), dict(duplicate=True)):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                self.evaluate(candidate, **change)
        self.archive[gateway]["sha"] = api["INSTALLED"]
        with self.assertRaises(AssertionError):
            self.evaluate(candidate)

    def test_wrong_path(self):
        other = "elsewhere/" + Path(gateway).name
        self.archive[other] = self.archive.pop(gateway)
        self.files[other] = self.files.pop(gateway)
        with self.assertRaises(KeyError):
            self.evaluate(candidate)

    def test_missing_archive_entry(self):
        del self.archive["file1"]
        del self.files["file1"]
        with self.assertRaises(AssertionError):
            self.evaluate(candidate)

    def test_profile(self):
        with self.assertRaises(AssertionError):
            self.evaluate(candidate, profile=b"changed")

    def test_input_pins_and_reapplication(self):
        for text in (updated, source.replace(api["INSTALLED"], api["LEGACY"]),
                     source.replace("def code():", "def code(): "),
                     source.replace("def identity9():", "def identity9(): ")):
            with self.assertRaises(ValueError):
                api["prepare"](text)

    def test_admission_and_return_paths(self):
        for name in ("preview", "verify_return", "returned_check", "resource_check"):
            self.assertTrue(calls(tree, name, "full"), name)
        self.assertTrue(calls(tree, "full", "ev.configuration"))
        self.assertTrue(calls(ast.parse(new), "configuration", "code"))
        self.assertEqual(source.splitlines()[2:], updated.splitlines()[2:])
        self.assertEqual(source.splitlines()[0], updated.splitlines()[0])
        self.assertEqual(ast.dump(function(ast.parse(old), "code").body[-2]),
                         ast.dump(function(ast.parse(new), "code").body[-2]))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    api = runpy.run_path(str(Path(__file__).with_name("gateway_snapshot.py")))
    source = Path(sys.argv.pop(1)).read_bytes().decode()
    expected = "a0a2fcf860b6a3139fd15f4ebbde362bb80c5d0806b0d4edb4903d2dcc670a2a"
    if hashlib.sha256(source.encode()).hexdigest() != expected:
        raise ValueError("unrecognized PAIR9 guest")
    updated = api["prepare"](source)
    tree = ast.parse(updated)
    gateway, = [n.value for n in ast.walk(function(tree, "identity9"))
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("/")]
    old = api["_literal"](ast.parse(source), "EVIDENCE")
    new = api["_literal"](tree, "EVIDENCE")
    previous, candidate = comparison(old), comparison(new)
    unittest.main()
