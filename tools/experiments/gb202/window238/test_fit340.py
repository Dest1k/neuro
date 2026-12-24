# SPDX-License-Identifier: MIT
"""Read only sealed inputs. Never evaluate command text or run the worker."""
import ast
import base64
import bz2
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import select336

CASE = os.environ.get("WINDOW238_FIT340")
EVIDENCE = "72fc6061a2cbcbe1f74769a4e10f99efa6e2167e5acf198a96ad5ced1f89694d"


def digest(data):
    return sha256(data).hexdigest()


def encode(modules):
    raw = json.dumps(modules, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    stream = bz2.compress(raw, 9)
    return raw, stream, base64.b85encode(stream)


def decode(block):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs) or any(type(v) is not str for v in data.values()):
            raise ValueError("invalid module map")
        return data

    decoder = bz2.BZ2Decompressor()
    raw = decoder.decompress(base64.b85decode(block), max_length=262144)
    if not decoder.eof or decoder.unused_data or not 0 < len(raw) < 262144:
        raise ValueError("invalid stream")
    result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if type(result) is not dict:
        raise ValueError("invalid outer shape")
    return result


class Transport(unittest.TestCase):
    def test_strict_limits(self):
        for overhead in (11840, 10836):
            capacity = (59999 - overhead) * 4 // 5
            size = lambda n: overhead + len(base64.b85encode(bytes(n)))
            self.assertLess(size(capacity), 60000)
            self.assertGreaterEqual(size(capacity + 1), 60000)
        raw = b'{"a":"b"}'
        full = raw.ljust(262143)
        self.assertEqual(decode(base64.b85encode(bz2.compress(full))), {"a": "b"})
        for bad in (full + b' ', b'{"a":"b","a":"c"}', b'{"x":1}', b'[]'):
            with self.assertRaises(ValueError):
                decode(base64.b85encode(bz2.compress(bad)))
        stream = bz2.compress(raw)
        for bad in (stream[:-1], stream + b'x', stream + stream):
            with self.assertRaises(ValueError):
                decode(base64.b85encode(bad))


@unittest.skipUnless(CASE, "private FIT340 and adjacent B64, PAIR329 archives")
class Closed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = Path(CASE)
        raw = (case / "sizes.json").read_bytes()
        if digest(raw) != EVIDENCE:
            raise ValueError("incorrect model")
        cls.model = json.loads(raw)
        cls.b = case.parent / "b64"
        cls.pair = case.parent / "pair329"

    def check_archive(self, row, modules, overhead):
        raw, stream, block = encode(modules)
        self.assertTrue(decode(block) == modules)
        for label, blob in (("json", raw), ("bz2", stream), ("b85", block)):
            self.assertEqual(row[label + "_bytes"], len(blob))
            self.assertEqual(row[label + "_sha256"], digest(blob))
        self.assertEqual(row["module_count"], len(modules))
        self.assertEqual(row["json_spare"], 262143 - len(raw))
        self.assertEqual(row["other_bytes"], overhead)
        self.assertEqual(row["command_bytes"], overhead + len(block))
        self.assertEqual(row["command_spare"], 59999 - overhead - len(block))
        self.assertGreaterEqual(min(row["json_spare"], row["command_spare"]), 0)
        self.assertEqual(row["bz2_capacity_fixed"], (59999 - overhead) * 4 // 5)
        self.assertEqual(row["bz2_spare_fixed"], row["bz2_capacity_fixed"] - len(stream))
        return block

    def test_actual_headers_and_variant(self):
        b, m = self.b, self.model
        origin = json.loads((b / "preserved/origin.json").read_bytes())
        release = (b / "release.sha256").read_bytes()
        self.assertEqual(digest(release), m["hashes"]["actual_release"])
        self.assertEqual(digest(release), origin["version"])
        for line in release.decode().splitlines():
            pin, path = line.split("  ")
            self.assertEqual(digest((b / path).read_bytes()), pin)
        controller = (b / "controller.py").read_bytes()
        self.assertEqual(digest(controller), m["hashes"]["controller"])
        staged, = [ast.literal_eval(node.value) for node in ast.parse(controller).body
                   if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "STAGED"]
        expected = origin["spec"]
        visited = set()
        for step, filename in (("launch", self.pair / "b64-launch.inc"),
                               ("stage", b / "stage.inc"), ("ready", self.pair / "b64-ready.inc")):
            cmd = filename.read_bytes()
            intent = json.loads((b / "issue" / (step + ".intent.json")).read_bytes())
            self.assertEqual(digest(cmd), m[step]["actual_sha256"])
            self.assertEqual(digest(cmd), intent["sha256"])
            self.assertLess(len(cmd), 60000)
            if step == "launch":
                self.assertEqual(len(cmd), m[step]["actual_bytes"])
                continue
            key = b"data" if step == "stage" else b"worker"
            split = b"\n" + key + b"='"
            self.assertEqual(cmd.count(split), 1)
            prefix, rest = cmd.split(split)
            body, suffix = rest.split(b"'", 1)
            modules = decode(body)
            self.assertEqual(set(modules), set(staged) if step == "stage" else set(expected)-set(staged))
            self.assertFalse(visited.intersection(modules))
            visited.update(modules)
            for name, value in modules.items():
                self.assertEqual(digest(value.encode()), expected[name])
                self.assertTrue(value.encode() == (b / "release" / name).read_bytes())
            overhead = len(cmd) - len(body)
            self.assertTrue(body == self.check_archive(m[step]["actual"], modules, overhead))
            if step == "ready":
                self.assertEqual(digest(Path(select336.__file__).read_bytes()), m["select_sha256"])
                reader = (b / "worker-preserved/worker25/fleet_drain.py").read_text()
                worker = select336.worker(modules["worker25.py"], reader)
                variant = dict(modules)
                variant["worker25.py"] = worker
                pin = digest(worker.encode())
                self.assertEqual(pin, m["worker"]["variant_sha256"])
                self.assertEqual(expected["worker25.py"], m["worker"]["original_sha256"])
                self.assertNotEqual(pin, expected["worker25.py"])
                self.assertEqual(len(worker.encode()), m["worker"]["variant_bytes"])
                self.assertLessEqual(len(worker.encode()), 131072)
                block = self.check_archive(m[step]["variant"], variant, overhead)
                projection = sha256(prefix + split)
                projection.update(block)
                projection.update(b"'" + suffix)
                self.assertEqual(projection.hexdigest(), m[step]["fixed_old_header_projection_sha256"])
                self.assertFalse(m[step]["fixed_old_header_executable"])
                old = expected["worker25.py"].encode() + b"  release/worker25.py\n"
                self.assertEqual(release.count(old), 1)
                self.assertEqual(digest(release.replace(old, pin.encode()+old[64:])),
                                 m["hashes"]["projected_release_only_worker_changed"])
        self.assertEqual(visited, set(expected))

    def test_separate_delivery(self):
        data = self.model["delivery"]
        receipt = json.loads((self.b / "delivery.json").read_bytes())["receipt"]
        self.assertEqual(receipt["pin"], data["package_pin"])
        self.assertEqual(receipt["total"], data["xz"])
        self.assertEqual(len(receipt["inventory"]), data["files"])
        self.assertIn("fleet_drain.py", receipt["inventory"])
        self.assertNotIn("worker25.py", receipt["inventory"])
        offset = 0
        for i in range(receipt["parts"]):
            part = self.b / "placement" / f"part{i}"
            cmd = part.with_suffix(".inc").read_bytes()
            intent = json.loads(part.with_suffix(".intent.json").read_bytes())
            self.assertEqual(digest(cmd), intent["sha256"])
            row = json.loads(part.with_suffix(".json").read_bytes())["data"]
            self.assertEqual(row["pin"], receipt["pin"])
            self.assertEqual(row["offset"], offset)
            self.assertEqual(row["end"]-offset, data["chunks"][i])
            self.assertLessEqual(row["end"]-offset, 600000)
            offset = row["end"]
            self.assertEqual(len(cmd), data["placement_commands"][i])
            self.assertLess(len(cmd), 900000)
        self.assertEqual(offset, receipt["total"])


if __name__ == "__main__":
    unittest.main()
