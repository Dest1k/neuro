"""Exercise the same BASE1 checks on bytes recovered from a compressed packet."""
import bz2
from hashlib import sha256
import json
import unittest

from package_links import verify_package_links
from test_package_links import fixture


class ReleaseTest(unittest.TestCase):
    def unpack(self, files):
        manifest = {k: sha256(v).digest() for k, v in files.items()}
        packet = bz2.compress(json.dumps({k: v.decode() for k, v in files.items()}).encode())
        unpacked = {k: v.encode() for k, v in json.loads(bz2.decompress(packet)).items()}
        self.assertEqual({k: sha256(v).digest() for k, v in unpacked.items()}, manifest)
        return unpacked

    def test_outer_manifest_alone_misses_comment_change(self):
        files = fixture()
        name = "release/responder52.py"
        original = files[name]
        files[name] = b"\nvalue = 1\n"
        with self.assertRaisesRegex(ValueError, "responder digest"):
            verify_package_links(self.unpack(files))
        files[name] = original
        verify_package_links(self.unpack(files))

    def test_repinning_job_alone_breaks_return(self):
        files = fixture(responder=b"\nvalue = 1\n")
        post = "release/post.py"
        correct = files[post]
        files[post] = fixture()[post]
        files[post] += b"# " + sha256(files["release/job.py"]).hexdigest().encode()
        with self.assertRaisesRegex(ValueError, "job digest"):
            verify_package_links(self.unpack(files))
        files[post] = correct
        verify_package_links(self.unpack(files))
