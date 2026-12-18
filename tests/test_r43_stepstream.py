"""Portable replay of synthetic STEPSTREAM1 wire evidence. No vLLM or Pydantic needed."""

import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from spec_decode_usage import inspect_capture

DONE = "data: [DONE]\n\n"
FULL = "full_on_detailed"
STOP = "content2+finish"
TOTAL = [4, 5, 9]
ERROR = {"error": {"code": 0, "message": "synthetic", "type": "fixture", "param": None}}


def read(frames):
    return inspect_capture("".join(frames).encode(), stream=True, http_status=200)


def body(frame):
    assert frame.startswith("data: ") and frame.endswith("\n\n")
    return json.loads(frame[6:-2])


class StreamEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads((ROOT / "reports/r43-stepstream-20261219.json").read_bytes())
        cls.original = report["original"]
        cls.rows = report["captures"]
        cls.normal = cls.rows[FULL]["frames"]

    def test_exact_input_series(self):
        raw = (
            json.dumps(self.original, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        ).encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "040ce45ef06596e10633f1d052e04bd6716ac02863cc8e92f227b2483f8ed8d4",
        )
        self.assertEqual(len(self.original), 10)

    def test_exact_sse_to_reader(self):
        expected = {
            "invalid": {
                "fault_off_detailed",
                "fault_on_detailed",
                "close_finish_off_detailed",
                "close_finish_on_detailed",
                "close_usage_on_detailed",
                "after_stop_on_detailed",
                "serialization_control",
            },
            "missing": {"full_on_none", "first_only_on_detailed", "empty_tail_on_detailed"},
            "no_usage": {"full_off_detailed", "continuous_off_detailed"},
            "no_steps": {"full_on_no_steps"},
            "summary": {"full_on_summary"},
            "detailed": {FULL, "force_off_detailed", "continuous_on_detailed"},
        }
        self.assertEqual(set(self.rows), set.union(*expected.values()))
        for state, names in expected.items():
            for name in names:
                with self.subTest(case=name):
                    row = self.rows[name]
                    actual = read(row["frames"])
                    self.assertEqual(actual, row["capture"])
                    self.assertEqual(actual["state"], state)
                    self.assertEqual(row["metadata"], None if state == "invalid" else TOTAL)
                    self.assertNotIn("itl_ms", actual)
                    counts = [
                        body(frame)["usage"]["completion_tokens"]
                        for frame in row["frames"]
                        if frame != DONE and body(frame).get("usage") is not None
                    ]
                    self.assertEqual(counts, row["usage_counts"])

    def test_raw_and_sse(self):
        for name, record in self.original.items():
            if name == "serialization_control":
                continue
            with self.subTest(name=name):
                raw, sse = record["raw"], record["sse"]
                frames = self.rows[name]["frames"]
                self.assertEqual([body(f) for f in frames if f != DONE], sse["serialized"])
                self.assertEqual(self.rows[name]["events"], sse["events"])
                self.assertEqual(raw["events"], [e for e in sse["events"] if e != "DONE"])
                self.assertEqual(raw["visible"], [r for r in sse["visible"] if r[0] != "DONE"])
                self.assertEqual(raw["meta"], sse["meta"])
                self.assertEqual(raw["build_returns"], sse["build_returns"])

    def test_normal_order(self):
        self.assertEqual(
            self.rows[FULL]["events"],
            [
                "group1",
                "role",
                "content1",
                "group2",
                STOP,
                "source_end",
                "build",
                "usage",
                "metadata",
                "DONE",
                "exhausted",
            ],
        )
        self.assertEqual(
            self.original[FULL]["sse"]["visible"],
            [["role", None], ["content1", None], [STOP, None], ["usage", None], ["DONE", TOTAL]],
        )
        self.assertEqual(self.rows["full_off_detailed"]["frames"], self.normal[:3] + [DONE])
        self.assertEqual(self.rows[FULL]["usage_counts"], [5])
        self.assertEqual(len(self.normal), 5)
        self.assertEqual(self.normal[-1], DONE)
        usage = body(self.normal[-2])
        self.assertEqual(usage["choices"], [])
        self.assertNotIn("metrics", usage["usage"])
        self.assertEqual(
            usage["usage"], {"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}
        )
        spec = usage["metrics"]["speculative_decoding"]
        self.assertEqual(spec["per_step_accepted"], [1, 2])
        self.assertEqual(spec["per_step_drafted"], [5, 5])

    def test_closed_before_resume(self):
        for name, cut in (
            ("close_finish_on_detailed", 3),
            ("close_finish_off_detailed", 3),
            ("close_usage_on_detailed", 4),
        ):
            self.assertEqual(self.rows[name]["frames"], self.normal[:cut])
            self.assertEqual(self.rows[name]["events"][-1], "closed")
            sse = self.original[name]["sse"]
            self.assertIs(sse["source_suspended"], cut == 3)
            self.assertTrue(sse["raw_suspended"])
            self.assertIsNone(sse["meta"])
            self.assertEqual(len(sse["build_returns"]), cut - 3)

    def test_error_after_finish_or_during_dump(self):
        for name in (
            "after_stop_on_detailed",
            "serialization_control",
            "fault_on_detailed",
            "fault_off_detailed",
        ):
            row = self.rows[name]
            finish = not name.startswith("fault_")
            frames = row["frames"]
            self.assertEqual(frames[:-2], self.normal[: 3 if finish else 2])
            self.assertEqual(body(frames[-2]), ERROR)
            self.assertEqual(frames[-1], DONE)
            self.assertEqual(row["capture"], {"state": "invalid"})
            self.assertNotIn("metadata", row["events"])
            self.assertEqual("build" in row["events"], name == "serialization_control")
        self.assertIn("failed_usage_dump", self.rows["serialization_control"]["events"])
        self.assertIn("source_error", self.rows["after_stop_on_detailed"]["events"])

    def test_missing_does_not_identify_origin(self):
        missing = self.rows["full_on_none"]["frames"]
        self.assertEqual(missing, self.rows["first_only_on_detailed"]["frames"])
        self.assertEqual(missing, self.rows["empty_tail_on_detailed"]["frames"])
        self.assertNotIn("metrics", body(missing[-2]))
        self.assertIn("empty_tail", self.rows["empty_tail_on_detailed"]["events"])
        for level, steps in (("summary", 2), ("no_steps", 0)):
            usage = body(self.rows["full_on_" + level]["frames"][-2])
            spec = usage["metrics"]["speculative_decoding"]
            self.assertEqual(spec["num_spec_steps"], steps)
            self.assertNotIn("per_step_accepted", spec)
            self.assertNotIn("per_step_drafted", spec)

    def test_continuous_and_forced(self):
        forced = self.rows["force_off_detailed"]
        self.assertEqual(forced, self.rows["continuous_on_detailed"])
        self.assertEqual(forced["usage_counts"], [0, 2, 5, 5])
        self.assertEqual(forced["frames"][-2:], self.normal[-2:])
        self.assertEqual(self.rows["continuous_off_detailed"], self.rows["full_off_detailed"])
        for frame in forced["frames"][:3]:
            self.assertNotIn("metrics", body(frame))
        self.assertEqual(read(forced["frames"][:-2] + [DONE]), {"state": "invalid"})

    def test_incomplete_or_corrupt_envelope(self):
        for end in range(len(self.normal)):
            self.assertEqual(read(self.normal[:end]), {"state": "invalid"})
        foreign = body(self.normal[-2])
        foreign["id"] = "different"
        self.assertEqual(
            read(self.normal[:-2] + ["data: " + json.dumps(foreign) + "\n\n", DONE]),
            {"state": "invalid"},
        )
        self.assertEqual(read(self.normal + [DONE]), {"state": "invalid"})


if __name__ == "__main__":
    unittest.main()
