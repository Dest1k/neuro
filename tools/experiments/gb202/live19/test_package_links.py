"""Synthetic fixtures only. No package is imported or dispatched."""
from hashlib import sha256
import unittest

from package_links import verify_package_links


def fixture():
    responder = b"# keep these bytes\nvalue = 1\n"
    stage = {key: key for key in ("APPGEN", "PROXY", "app_hash", "boot", "file",
                                  "group_end", "instance", "profile", "services")}
    job = (f"REPLY_SHA = '{sha256(responder).hexdigest()}'\n"
           f"expected = {stage!r}\nNEW = 'app_hash'\n"
           "def integrity():\n    assert sha(base / 'responder52.py') == REPLY_SHA\n"
           "raise RuntimeError('must never import the job')\n").encode()
    return {"release/responder52.py": responder, "release/job.py": job,
            "release/post.py": ("assert __debug__ and src.resolve() == src and "
                                "hashlib.sha256(src.read_bytes()).hexdigest() == "
                                f"'{sha256(job).hexdigest()}'\n").encode(),
            "release/stage.inc": f"expect = {stage!r}\n".encode()}


class PackageLinks(unittest.TestCase):
    def setUp(self):
        self.files = fixture()

    def test_exact_bytes(self):
        verify_package_links(self.files)

    def test_rebuilt_manifest_with_comments_removed(self):
        self.files["release/responder52.py"] = b"value = 1\n"
        manifest = {k: sha256(v).digest() for k, v in self.files.items()}
        self.assertTrue(all(sha256(v).digest() == manifest[k] for k, v in self.files.items()))
        with self.assertRaisesRegex(ValueError, "responder digest"):
            verify_package_links(self.files)

    def test_duplicate_pin(self):
        self.files["release/job.py"] += b"REPLY_SHA = 'different'\n"
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            verify_package_links(self.files)

    def test_job_changed(self):
        self.files["release/job.py"] += b"# new job\n"
        with self.assertRaisesRegex(ValueError, "job digest"):
            verify_package_links(self.files)

    def test_digest_in_comment_only(self):
        self.files["release/post.py"] = b"# " + self.files["release/post.py"]
        with self.assertRaisesRegex(ValueError, "job digest"):
            verify_package_links(self.files)

    def test_responder_assertion_missing(self):
        key = "release/job.py"
        self.files[key] = self.files[key].replace(b"assert sha(", b"return sha(")
        with self.assertRaisesRegex(ValueError, "responder check"):
            verify_package_links(self.files)

    def test_stage_generation(self):
        key = "release/stage.inc"
        self.files[key] = self.files[key].replace(b"'APPGEN': 'APPGEN'", b"'APPGEN': 'other'")
        with self.assertRaisesRegex(ValueError, "stage binding"):
            verify_package_links(self.files)

    def test_incomplete_stage(self):
        self.files["release/stage.inc"] = b"expect = {}\n"
        with self.assertRaisesRegex(ValueError, "stage binding"):
            verify_package_links(self.files)


if __name__ == "__main__":
    unittest.main()
