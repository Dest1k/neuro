# SPDX-License-Identifier: MIT
"""Compile the real host ledger with synthetic inputs in a disposable directory."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))
from generate248 import BASE, PINS, checked, generate, ledger, once
from parse248 import parse
from journal_bins import journal_bins


def instrument(out):
    def run(*cmd):
        subprocess.run(cmd, check=True, cwd=out, timeout=60)

    def patch(base, diff, target):
        run("patch", "--batch", "--silent", "--forward", "--fuzz=0",
            "-o", target, ROOT / "native" / base, "-i", HERE.parent / (diff + ".patch"))

    (out / "include/neuro").mkdir(parents=True)
    (out / "neuro").mkdir()
    patch("host/miner_ledger.cpp", "cancel141/ledger", "fleet146_ledger.cpp")
    patch("include/neuro/miner_ledger.hpp", "cancel141/api", "include/neuro/miner_ledger.hpp")
    patch("host/miner_engine.cpp", "fleet146/engine", "engine.cpp")
    patch("host/inference_gate.cpp", "fleet146/gate", "gate.cpp")
    patch("include/neuro/inference_gate.hpp", "fleet146/gate_api", "neuro/inference_gate.hpp")

    def change(diff):
        run("patch", "--batch", "--silent", "--forward", "--fuzz=0",
            "-p1", "-i", HERE.parent / (diff + ".patch"))

    change("drain157/drain")
    change("drain157/engine")
    (out / "neuro/inference_gate.hpp").rename(out / "gate.hpp")
    change("renew150/bounded")
    (out / "gate.hpp").rename(out / "include/neuro/inference_gate.hpp")
    for name in ("gate", "engine"):
        (out / f"{name}.cpp").rename(out / f"fleet146_{name}.cpp")
    change("settle166/settle")
    run(sys.executable, "-BS", BASE / "generate_control.py", out)
    run(sys.executable, "-IBS", BASE / "generate_compute.py", ROOT, out)
    generate(out)

    # Compile CPU objects only. No pool, connection, CUDA build or engine launch.
    blake = ROOT / "upstream/blake3/c"
    run("cc", "-std=c11", "-DBLAKE3_USE_NEON=0", "-DBLAKE3_NO_AVX512", "-DBLAKE3_NO_AVX2",
        "-DBLAKE3_NO_SSE2", "-DBLAKE3_NO_SSE41", "-c",
        blake / "blake3.c", blake / "blake3_dispatch.c", blake / "blake3_portable.c")
    includes = ("native/include", "native/host", "upstream/cppminer/include",
                "upstream/blake3/c", "tools/experiments/gb202/drain157", "native")
    flags = ["-std=c++17", "-Ibins248-src", "-Iinclude", *("-I" + str(ROOT / p) for p in includes),
             "-ffunction-sections", "-fdata-sections", "-pthread", "-DBLAKE3_USE_NEON=0"]
    run("g++", *flags, "-fsyntax-only", "fleet146_engine.cpp", "fleet146_gate.cpp", "profile212_job.cpp")
    run("g++", *flags, "-Wall", "-Wextra", "-Werror", "-Wl,--gc-sections",
        HERE / "test_bins248.cpp", "bins248-src/bins248_ledger.cpp", ROOT / "native/proof/pearl_proof.cpp",
        "blake3.o", "blake3_dispatch.o", "blake3_portable.o", "-o", "test248")


class Bins248(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.build = Path(temp.name)
        instrument(cls.build)
        cls.raw = subprocess.check_output([cls.build / "test248", cls.build / "example"], timeout=15)

    def test_sites_and_eviction(self):
        flat, split, external = parse(self.raw)
        by_site = journal_bins(flat, split)
        self.assertEqual(sum(sum(row) for row in by_site.values()), flat["rewrite"][1])
        for key in ("rewrite", "file_sync", "directory_sync"):
            self.assertEqual(flat[key][0], 13)
            self.assertEqual([row[key][0] for row in split.values()], [9, 2, 1, 1])
        for key in ("file_sync", "directory_sync"):
            self.assertEqual([row[key][0] for row in external.values()], [1, 0, 0, 0])

    def test_pair_identity(self):
        a, b = self.raw.splitlines(keepends=True)
        for bad in (a, b, b + a, a + b + b, a + b.replace(b" 61440 ", b" 122880 "),
                    a + b.replace(b"claim.", b"reserve."), a + b + b"\n" + a,
                    a + b + b"\n" + b, a + b.rsplit(b" ", 1)[0]):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_partitions(self):
        for key, bad in (
            (b"claim.external_file_sync", b"0,0,0,0"),
            (b"reserve.external_file_sync", b"0,1,1,0"),
            (b"claim.external_directory_sync", b"1,0,0,1"),
            (b"finish.external_file_sync", b"1,2,1,0"),
            (b"other.external_directory_sync", b"18446744073709551616,0,0,0"),
            (b"claim.file_sync", b"8,8,1,0"),
            (b"claim.rewrite", b"9,0,0,0"),
            (b"reserve.directory_sync", b"2,0,0,2"),
        ):
            mutated = re.sub(re.escape(key) + rb"=[0-9,]+", key + b"=" + bad, self.raw)
            self.assertNotEqual(mutated, self.raw)
            with self.assertRaises(ValueError):
                parse(mutated)

    def test_source_pins(self):
        for name, digest in PINS.items():
            checked(self.build / name, digest)
        with self.assertRaises(ValueError):
            checked(self.build / "bins248-src/bins248_ledger.cpp", PINS["fleet146_ledger.cpp"])
        with self.assertRaises(ValueError):
            once("XX", "X", "Y")
        with self.assertRaises(ValueError):
            ledger((self.build / "bins248-src/bins248_ledger.cpp").read_text())


if __name__ == "__main__":
    unittest.main()
