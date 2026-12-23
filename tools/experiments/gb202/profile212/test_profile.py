# SPDX-License-Identifier: MIT
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from attempt_cost import equivalent
from report import parse, report


class Profile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "stages"
            subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-pthread", "-O2", str(Path(__file__).with_name("test_stages.cpp")),
                            "-o", str(exe)], check=True)
            cls.row = subprocess.check_output([exe], timeout=10)

    def test_partition(self):
        data = parse(b"other\n" + self.row + b"finished\n")
        self.assertEqual(sum(data["disjoint_ns"].values()), 10_000_000)
        self.assertEqual(data["completed"], 1)
        self.assertEqual(data["timers"]["rewrite"]["calls"], 0)

    def test_bad_rows(self):
        for row in (b"", self.row * 2, self.row.replace(b" 61440 ", b" 61441 "),
                    self.row.replace(b"receive=0,0,0,0", b"receive=0,0,0,1"),
                    self.row.replace(b"renew=", b"panel="),
                    self.row.replace(b"accept=0,0,0,0", b"accept=1,1,1,0"),
                    self.row.replace(b" 1 61440 ", b" 2 61440 ")):
            with self.assertRaises(ValueError):
                parse(row)

    def test_bound_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pins = {}
            for rank in "0123":
                p = root / "worker-preserved" / rank / "output"
                p.parent.mkdir(parents=True)
                p.write_bytes(self.row)
                pins[rank] = hashlib.sha256(self.row).hexdigest()
            (root / "preserved").mkdir()
            (root / "preserved/wstop.json").write_text(json.dumps(dict(output_sha256=pins)))
            data = report(root)
            self.assertEqual(data["completed"], 4)
            self.assertAlmostEqual(sum(data["disjoint_us"].values()), data["wall_us"])
            p.write_bytes(self.row + b"\n")
            with self.assertRaises(ValueError):
                report(root)

    def test_match_common_minute(self):
        from matched import minute
        from test_measure_steady import run_data

        meta, rows = run_data()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            worker = root / "worker-preserved"
            (root / "preserved").mkdir()
            meta.update(output_sha256={}, exe_sha256="synthetic")
            for key, series in rows.items():
                meta["phases"][2]["workers"][key]["ack_tiles"] *= 61440
                (worker / key).mkdir(parents=True)
                raw = b"".join(b"NPROG1 %d %d %d\n" % (t, count * 61440, duty)
                               for t, count, duty in series) + self.row
                (worker / key / "output").write_bytes(raw)
                meta["output_sha256"][key] = hashlib.sha256(raw).hexdigest()

            def bind():
                data = json.dumps(meta).encode()
                (worker / "result.json").write_bytes(data)
                stop = dict(sha256=hashlib.sha256(data).hexdigest(),
                            output_sha256=meta["output_sha256"])
                (root / "preserved/wstop.json").write_text(json.dumps(stop))

            bind()
            self.assertEqual(minute(root, profile=True)["profile"]["completed"], 4)
            path = worker / "3" / "output"
            for left, right in ((b"12000000001", b"1000000000"),
                                (b"12010000001", b"16010000001")):
                new = raw.replace(left, right)
                path.write_bytes(new)
                meta["output_sha256"]["3"] = hashlib.sha256(new).hexdigest()
                bind()
                with self.assertRaises(ValueError):
                    minute(root, profile=True)

    def test_quad1_b39(self):
        ref = sum(t * 524288 / s / 1e12 for t, s in (
            (26994278400, 49.946381), (26058424320, 49.943695),
            (27072921600, 49.945332), (27041464320, 49.943554)))
        data = equivalent(96635781120 * 524288 / 60e12, 96959201280 * 524288 / 60e12, ref)
        self.assertEqual([round(x, 3) for x in data["delta_us"]], [37.545, 38.054])
        self.assertAlmostEqual(data["goal_us"][0], 128.84901888)
        self.assertAlmostEqual(data["save_us"][1][1], 35.453971136)
        self.assertEqual(equivalent(1000, 1100, 800, goals=[999])["save_us"], [(0, 0)])
        for bad in (-1, 0, False, float("inf"), float("nan"), 1002):
            with self.assertRaises(ValueError):
                equivalent(bad, 1001, 1002)


if __name__ == "__main__":
    unittest.main()
