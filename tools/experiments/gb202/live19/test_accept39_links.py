"""Reproduce the two embedded BASE1 hashes without importing staged code."""
import ast
import bz2
from hashlib import sha256
import json
import unittest


def check_release(files):
    """Check the final byte strings after all edits, including comment removal."""
    job = files["job.py"]
    pins = [node.value for node in ast.parse(job).body
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "REPLY_SHA" for t in node.targets)]
    if len(pins) != 1 or ast.literal_eval(pins[0]) != sha256(files["responder52.py"]).hexdigest():
        raise ValueError("job.py does not match responder52.py")

    # The return script compares the exact job bytes. Comments do not count as a pin.
    pins = [node.comparators[0] for stmt in ast.parse(files["post.py"]).body
            if isinstance(stmt, ast.Assert)
            for node in ast.walk(stmt.test) if isinstance(node, ast.Compare)
            and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq)
            and ast.unparse(node.left) == "hashlib.sha256(src.read_bytes()).hexdigest()"]
    if len(pins) != 1 or ast.literal_eval(pins[0]) != sha256(job).hexdigest():
        raise ValueError("post.py does not match job.py")


def sample(responder):
    job = b"REPLY_SHA = '%b'\n" % sha256(responder).hexdigest().encode()
    post = b"assert __debug__ and hashlib.sha256(src.read_bytes()).hexdigest() == '%b'\n"
    return {"responder52.py": responder, "job.py": job,
            "post.py": post % sha256(job).hexdigest().encode()}


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.original = b"# maintenance notice\nstatus = 503\n"
        self.stripped = b"\nstatus = 503\n"

    def test_outer_manifest_alone_misses_comment_change(self):
        files = sample(self.original)
        files["responder52.py"] = self.stripped
        manifest = {k: sha256(v).digest() for k, v in files.items()}
        packet = bz2.compress(json.dumps({k: v.decode() for k, v in files.items()}).encode())
        unpacked = {k: v.encode() for k, v in json.loads(bz2.decompress(packet)).items()}
        self.assertEqual({k: sha256(v).digest() for k, v in unpacked.items()}, manifest)
        with self.assertRaisesRegex(ValueError, "responder52"):
            check_release(unpacked)
        files["responder52.py"] = self.original
        check_release(files)

    def test_repinning_job_alone_breaks_return(self):
        files = sample(self.stripped)
        files["post.py"] = sample(self.original)["post.py"]
        files["post.py"] += b"# " + sha256(files["job.py"]).hexdigest().encode()
        with self.assertRaisesRegex(ValueError, "post.py"):
            check_release(files)
        check_release(sample(self.stripped))
