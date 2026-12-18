"""Portable checks of the STEPKEY1 evidence and collector assertions."""

import asyncio
import json
import sys
import unittest
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import replay_r43_stepkey as sk


class StepKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT / "reports/r43-stepkey-20261219.json").read_bytes())

    def test_original_digest(self):
        original = self.report.copy()
        del original["late_stop"]
        raw = (json.dumps(original, sort_keys=True, indent=2) + "\n").encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "bca66dcc11545a51b81b94d8c67fa6f133e5aa8d609eee3eb549cc146ec19baa",
        )

    def test_registration_order_and_omissions(self):
        rows = self.report["registration"]
        sk.check_registration(rows, "distinct")
        self.assertEqual(rows[2]["mapping"]["same"], [sk.A, sk.B])
        self.assertEqual(rows[2]["states"], [sk.A, sk.N, sk.B])
        for i in range(len(rows)):
            with self.assertRaises(AssertionError):
                sk.check_registration(rows[:i] + rows[i + 1 :], "distinct")

    def test_key_selection_repeat_and_faults(self):
        cases = self.report["distinct"]
        expected = {
            "external": [sk.A, sk.B],
            "internal_A": [sk.A],
            "internal_B": [sk.B],
            "after_A_external": [sk.B],
            "after_A_internal_A": [],
            "after_A_internal_B": [sk.B],
            "internal_as_external": [],
            "external_as_internal": [],
            "duplicate_external_list": [sk.A, sk.B],
        }
        faults = {k + "_fault" for k, v in expected.items() if v and k != "duplicate_external_list"}
        self.assertEqual(set(cases), set(expected) | faults)
        for key, row in cases.items():
            with self.subTest(key=key):
                first, second = row["calls"]
                base = key.removesuffix("_fault")
                self.assertEqual(first["ids"], expected[base])
                self.assertEqual(first["error"], key in faults)
                self.assertEqual(first["at_entry"], cases[base]["calls"][0]["at_entry"])
                self.assertEqual(second, dict(first, ids=[], error=False))
                self.assertEqual(row["final"], cases[base]["final"])
                self.assertEqual(row["final"]["slots"]["N"], ["other", "stop", [33], [103]])
                self.assertEqual(row["final"]["states"], [])
                self.assertEqual(row["final"]["mapping"], {})

    def test_repeated_internal_list(self):
        self.assertTrue(self.report["direct_list_controls_match"])
        row = self.report["repeated_internal_list"]
        self.assertEqual(
            (row["error"], row["line"], row["calls_before_followup"]), ("ValueError", 624, 0)
        )
        self.assertEqual(row["partial"]["states"], [sk.A, sk.N, sk.B])
        self.assertEqual(row["partial"]["mapping"], {"same": [sk.B], "other": [sk.N]})
        self.assertEqual(row["following_external"]["ids"], [sk.B])
        self.assertEqual(row["following_external"]["at_entry"]["states"], [sk.A, sk.N])

    def test_collision_controls(self):
        for name, mode in (("disabled", "disabled"), ("same_prefix", "prefix")):
            row = self.report[name]
            sk.check_registration(row["registration"], mode)
            self.assertEqual(row["keys"]["A"], row["keys"]["B"])
            self.assertEqual([x["ids"] for x in row["calls"]], [[], []])
            self.assertEqual(
                row["final"]["slots"], {"A": "STREAM_FINISHED", "B": None, "N": sk.STOP["N"]}
            )

    def test_late_stop_pairs(self):
        rows = self.report["late_stop"]
        self.assertCountEqual(
            [(r["width"], r["order"], r["partial"]) for r in rows],
            product((1, 2), ("AN", "NA"), (False, True)),
        )
        for row in rows:
            broken = row["partial"]
            affected = broken and row["order"] == "AN"
            self.assertIs(row["next_input"], not broken)
            self.assertEqual(row["handler_error"], "ValueError" if broken else None)
            self.assertEqual(row["states"], [sk.N] if affected else [])
            mapping = {"same": []} if broken else {}
            if affected:
                mapping["other"] = [sk.N]
            self.assertEqual(row["mapping"], mapping)
            self.assertEqual(
                row["reads"],
                {
                    "A": sk.STOP["A"],
                    "B": sk.ABORT["B"],
                    "N": "ValueError" if affected else sk.STOP["N"],
                },
            )

    def test_source_mismatch_fails_before_parse(self):
        with TemporaryDirectory() as tmp:
            engine = Path(tmp) / "v1" / "engine"
            engine.mkdir(parents=True)
            (engine / "__init__.py").write_bytes(b"invalid (")
            with self.assertRaisesRegex(ValueError, "r43 source mismatch"):
                sk.load_snapshot(Path(tmp))


class Slot:
    def __init__(self):
        self.output = None
        self.ready = asyncio.Event()

    def put(self, value):
        self.output = value
        self.ready.set()

    def get_nowait(self):
        value, self.output = self.output, None
        self.ready.clear()
        if isinstance(value, Exception):
            raise value
        return value


class Collector(sk.Record, Slot):
    pass


def output(token):
    return NS(
        finished=True,
        request_id="same",
        prompt_token_ids=[101],
        outputs=[NS(finish_reason="stop", token_ids=[token])],
    )


class ReadTests(unittest.TestCase):
    def test_normal_reads(self):
        for value in (output(11), ValueError(), sk.STREAM_FINISHED, None):
            q = Collector()
            if value is not None:
                q.put(value)
            q.check_read()

    def test_swapped_after_write(self):
        a, b = Collector(), Collector()
        a.put(output(11))
        b.put(output(22))
        a.output, b.output = b.output, a.output
        for q in (a, b):
            with self.assertRaises(AssertionError):
                q.check_read()

    def test_changed_in_place(self):
        q = Collector()
        q.put(output(33))
        q.output.outputs[0].token_ids[:] = [44]
        with self.assertRaises(AssertionError):
            q.check_read()

    def test_wrong_return_with_identical_content(self):
        q = Collector()
        q.put(output(11))
        get = q.get_nowait
        q.get_nowait = lambda: output(11) if get() is not None else None
        with self.assertRaises(AssertionError):
            q.check_read()

    def test_error_must_be_raised(self):
        q = Collector()
        q.put(ValueError())

        def return_instead():
            value, q.output = q.output, None
            q.ready.clear()
            return value

        q.get_nowait = return_instead
        with self.assertRaises(AssertionError):
            q.check_read()


if __name__ == "__main__":
    unittest.main()
