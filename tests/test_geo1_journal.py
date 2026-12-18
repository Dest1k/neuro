"""Offline v1 traces for the two GEO1 dual-width recovery cases."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPE = "synthetic-geo1"

# The real writer touches only a new temporary journal. Connection epochs and
# intents are journal entries. No network, proof or search code is executed.
FIXTURE = r"""
#include "neuro/search_journal.hpp"
#include <stdexcept>
using namespace neuro::host;
int main(int argc, char** argv) {
    if (argc != 3 || std::filesystem::exists(argv[1])) return 2;
    const std::string mode = argv[2];
    for (int phase = 0; phase < 4; ++phase) {
        SearchJournal journal(argv[1], "synthetic-geo1");
        Job job;
        job.job_id = "synthetic";
        job.connection = journal.next_connection();
        job.target[2] = 8;
        const bool start_wide = mode != "normal";
        const bool wide = phase % 2 == 0 ? start_wide : !start_wide;
        job.shape = {1536, wide ? 6016 : 5120};
        job.gzip = true;
        Seed seed{};
        if (mode == "different_seed" && phase % 2) seed[0] = 1;
        const auto bound = journal.bind(job, seed, 8, 1);
        const auto id = bound.work_id, i = bound.next_attempt;
        if (phase == 2 && mode == "retry") {
            // Width 6016 has returned. Its index 0 was recovered as uncertain.
            try {
                journal.send_intent(id, 0, job.connection, 3);
                return 3;
            } catch (const std::runtime_error& e) {
                if (std::string(e.what()).find("unsent found attempt") == std::string::npos)
                    throw;
            }
        }
        journal.begin(id, i);
        journal.finish(id, i, AttemptOutcome::found);
        journal.send_intent(id, i, job.connection, 2);
        const int dropped = mode == "normal" ? -1 : (mode == "second" ? 1 : 0);
        if (phase != dropped)
            journal.response(id, i, job.connection, 2, mode != "reject" || phase != 1);
    }
}
"""


def build(directory):
    """Build just the local reader and fixture writer on Linux with GCC."""
    directory = Path(directory).resolve()
    blake = ROOT / "upstream/blake3/c"

    def compile_local(*args):
        subprocess.run(args, cwd=directory, check=True, timeout=90)

    modules = ("blake3", "blake3_dispatch", "blake3_portable")
    compile_local(
        "gcc",
        "-std=c11",
        "-O2",
        "-DBLAKE3_USE_NEON=0",
        "-DBLAKE3_NO_AVX512",
        "-DBLAKE3_NO_AVX2",
        "-DBLAKE3_NO_SSE41",
        "-DBLAKE3_NO_SSE2",
        "-c",
        *(blake / f"{module}.c" for module in modules),
    )
    flags = [
        "g++",
        "-std=c++17",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-O2",
        "-DNEURO_GB202GEO1=1",
        "-ffunction-sections",
        "-fdata-sections",
        "-I",
        ROOT / "native/include",
        "-I",
        blake,
        "-I",
        ROOT / "upstream/cppminer/include",
    ]
    # Only scaled_target is needed from pearl_proof. Discard unused sections
    # instead of requiring a pre-existing proof build or the Rust archive.
    compile_local(*flags, "-c", ROOT / "native/proof/pearl_proof.cpp")
    objects = ["pearl_proof.o", *(f"{name}.o" for name in modules)]
    (directory / "fixture.cpp").write_text(FIXTURE, encoding="utf-8")
    for tool, sources in (
        ("geo1_journal", [ROOT / "tools/experiments/gb202/geo1_journal.cpp"]),
        ("fixture", ["fixture.cpp", ROOT / "native/host/search_journal.cpp"]),
    ):
        compile_local(*flags, *sources, *objects, "-Wl,--gc-sections", "-o", tool)
    return directory / "geo1_journal", directory / "fixture"


def read_journal(tool, path, scope):
    return json.loads(
        subprocess.check_output([tool, path, "--scope", scope], timeout=10)
    )


def expected_trace(case):
    """Contract for these two experiments only. A recover carries no request ID."""
    widths = {"dual_shape_change": (5120, 6016), "dual_uncertain": (6016, 5120)}[case]
    frames = []
    works = []

    def frame(kind, **fields):
        frames.append(dict(sequence=len(frames) + 1, kind=kind, **fields))

    frame("header")
    for work_id, width in enumerate(widths, 1):
        works.append(
            {
                "work_id": work_id,
                "shape": [1536, width],
                "cert_version": 3,
                "limit": 8,
                "last_connection": work_id + 2,
                "next_attempt": 2,
                "attempts": [],
            }
        )

    for connection, work_id, index in ((1, 1, 0), (2, 2, 0), (3, 1, 1), (4, 2, 1)):
        position = {"work_id": work_id, "index": index}
        wire = {"connection": connection, "request_id": 2}
        lost = case == "dual_uncertain" and connection == 1
        frame("connection", connection=connection)
        frame(
            "work" if index == 0 else "binding", work_id=work_id, connection=connection
        )
        frame("begin", outcome="running", **position)
        frame("finish", outcome="found", **position)
        frame("intent", outcome="intent", **position, **wire)
        if lost:
            frame("recover", outcome="uncertain", **position)
        else:
            frame("response", outcome="accepted", **position, **wire)
        works[work_id - 1]["attempts"].append(
            dict(
                index=index,
                generation=1,
                outcome="uncertain" if lost else "accepted",
                **wire,
            )
        )
    return {
        "schema": "neuro.geo1_journal_projection.v1",
        "connection": 4,
        "same_input": True,
        "works": works,
        "frames": frames,
    }


def verify(data, case):
    # Compare ordered arrays and exact JSON types (in Python True == 1).
    expected = expected_trace(case)
    if data.keys() != expected.keys():
        raise ValueError(f"{case} unexpected fields")
    for key, value in expected.items():
        if json.dumps(data[key], sort_keys=True) != json.dumps(value, sort_keys=True):
            raise ValueError(f"{case} mismatch in {key}")


@unittest.skipUnless(
    sys.platform == "linux" and shutil.which("gcc") and shutil.which("g++"),
    "GEO1 binary journal tests require Linux and GCC",
)
class JournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.reader, writer = build(cls.root)
        cls.raw = {}
        cls.reports = {}
        for mode in ("normal", "lost", "second", "reject", "different_seed", "retry"):
            path = cls.root / f"{mode}.journal"
            subprocess.run([writer, path, mode], check=True, timeout=10)
            cls.raw[mode] = path.read_bytes()
            cls.reports[mode] = read_journal(cls.reader, path, SCOPE)
            if path.read_bytes() != cls.raw[mode]:
                raise AssertionError("reader changed the journal")

    def test_native_roundtrip(self):
        verify(self.reports["normal"], "dual_shape_change")
        verify(self.reports["lost"], "dual_uncertain")

    def test_recovered_index_cannot_be_submitted_again(self):
        self.assertEqual(self.raw["retry"], self.raw["lost"])
        verify(self.reports["retry"], "dual_uncertain")

    def test_valid_chains_wrong_experiment(self):
        # The second send can be the lost one with exactly the same totals.
        for mode in ("second", "reject", "different_seed"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                verify(self.reports[mode], "dual_uncertain")

    def test_exact_attempts_and_frames(self):
        def mutate(change):
            data = deepcopy(self.reports["lost"])
            change(data["frames"], data["works"])
            with self.assertRaises(ValueError):
                verify(data, "dual_uncertain")

        mutate(lambda f, w: f[5].update(request_id=99))
        mutate(lambda f, w: f[5].update(connection=2))
        mutate(lambda f, w: w[0]["attempts"][0].update(index=1))
        mutate(lambda f, w: f[12].update(outcome="rejected"))
        mutate(lambda f, w: f[18].update(f[12], sequence=19))
        mutate(lambda f, w: f[17].update(f[5], sequence=18))
        mutate(lambda f, w: f[6].update(work_id=2))

        def late_recovery(frames, _works):
            frames[6], frames[7] = frames[7], frames[6]
            frames[6]["sequence"], frames[7]["sequence"] = 7, 8

        def swap_works(frames, _works):
            for entry in frames:
                if "work_id" in entry:
                    entry["work_id"] = 3 - entry["work_id"]

        mutate(late_recovery)
        mutate(swap_works)
        normal = deepcopy(self.reports["normal"])
        normal["frames"].clear()
        with self.assertRaises(ValueError):
            verify(normal, "dual_shape_change")

    def assert_rejected(self, raw, *args):
        path = self.root / "bad.journal"
        path.write_bytes(raw)
        proc = subprocess.run(
            [self.reader, path, *args], capture_output=True, timeout=10, check=False
        )
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(proc.stdout)
        self.assertEqual(path.read_bytes(), raw)

    def test_scope_is_mandatory(self):
        for args in (
            (),
            ("--scope",),
            ("--scope", ""),
            ("--scope", "other"),
            ("--bad", SCOPE),
        ):
            with self.subTest(args=args):
                self.assert_rejected(self.raw["lost"], *args)

    def test_damaged_binary(self):
        raw = self.raw["lost"]
        for offset in (0, 4, 12, 44, -1):  # length, sequence, parent, payload, digest
            bad = bytearray(raw)
            bad[offset] ^= 1
            self.assert_rejected(bad, "--scope", SCOPE)
        self.assert_rejected(raw[:-7], "--scope", SCOPE)

    def test_valid_prefix_without_last_response(self):
        # A complete prefix still has a valid chain. Reading it must not
        # append a recovery, and a pending intent cannot count as accepted.
        raw = self.raw["lost"]
        offset = 0
        for _ in range(24):
            offset += 76 + int.from_bytes(raw[offset : offset + 4], "little")
        path = self.root / "prefix.journal"
        path.write_bytes(raw[:offset])
        data = read_journal(self.reader, path, SCOPE)
        self.assertEqual(path.read_bytes(), raw[:offset])
        prefix = expected_trace("dual_uncertain")
        prefix["frames"].pop()
        prefix["works"][1]["attempts"][1]["outcome"] = "intent"
        self.assertEqual(data, prefix)
        with self.assertRaises(ValueError):
            verify(data, "dual_uncertain")


if __name__ == "__main__":
    unittest.main()
