"""Exercise stage preparation with inert fixture data only."""
import base64
import bz2
from hashlib import sha256
import json
import unittest

from stage_command import checked_stage
from test_package_links import fixture


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.files = fixture()
        self.entries = {k.split("/")[1]: v.decode() for k, v in self.files.items()
                        if k.endswith(".py")}
        self.origin = dict(event="baseline", spec={
            k: sha256(v.encode()).hexdigest() for k, v in self.entries.items()})
        self.config = dict(floor={"active": 0}, last_seen={"active": 1}, reconciled=(1, 2))

    def command(self, raw=None, extra=b""):
        if raw is None:
            raw = json.dumps(self.entries).encode()
        data = base64.b85encode(bz2.compress(raw) + extra).decode()
        values = dict(step="stage", origin=self.origin, data=data, **self.config)
        return "".join(f"{key}={value!r}\n" for key, value in values.items())

    def check(self, command):
        return checked_stage(command, self.files, self.origin, self.config)

    def test_exact_string(self):
        cmd = self.command() + "raise RuntimeError('must never execute')\n"
        self.assertIs(self.check(cmd), cmd)

    def test_short_limit_in_bytes(self):
        cmd = self.command() + "#é"
        near = cmd + " " * (59999 - len(cmd.encode()))
        self.assertEqual(self.check(near), near)
        with self.assertRaisesRegex(ValueError, "too large"):
            self.check(near + " ")

    def test_different_operation(self):
        with self.assertRaisesRegex(ValueError, "binding"):
            self.check(self.command().replace("baseline", "other"))

    def test_changed_progress(self):
        cmd = self.command()
        self.config["last_seen"]["active"] += 1
        with self.assertRaisesRegex(ValueError, "binding"):
            self.check(cmd)

    def test_duplicate_assignment(self):
        with self.assertRaisesRegex(ValueError, "duplicate stage"):
            self.check(self.command() + "data='more'\n")

    def test_duplicate_file(self):
        with self.assertRaisesRegex(ValueError, "duplicate guest"):
            self.check(self.command(b'{"a":"1","a":"2"}'))

    def test_missing_entry(self):
        del self.entries["post.py"]
        with self.assertRaisesRegex(ValueError, "inventory"):
            self.check(self.command())

    def test_changed_bytes(self):
        self.entries["responder52.py"] += "\n"
        with self.assertRaisesRegex(ValueError, "bytes changed"):
            self.check(self.command())

    def test_wrong_spec(self):
        self.origin["spec"]["job.py"] = "0"*64
        with self.assertRaisesRegex(ValueError, "bytes changed"):
            self.check(self.command())

    def test_extra_compressed_stream(self):
        with self.assertRaisesRegex(ValueError, "archive"):
            self.check(self.command(extra=bz2.compress(b"{}")))

    def test_oversize_raw(self):
        with self.assertRaisesRegex(ValueError, "archive"):
            self.check(self.command(b" " * 262144))


if __name__ == "__main__":
    unittest.main()
