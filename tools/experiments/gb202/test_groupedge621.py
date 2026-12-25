# SPDX-License-Identifier: MIT
import unittest

from groupedge621 import decompose

SOURCE = {"engine": "r43", "send": "output", "receive": "client"}
SEMANTICS = {
    "engine": "cumulative-group-ready",
    "send": "cumulative-group-sent",
    "receive": "cumulative-group-received",
}


def mark(kind, start, end, ns, event, **overrides):
    value = {
        "kind": kind,
        "from_tokens": start,
        "to_tokens": end,
        "source": SOURCE[kind],
        "semantics": SEMANTICS[kind],
        "event_id": event,
        "request_id": "fixture-request",
        "generation": "fixture-generation",
        "clock_id": "fixture-clock",
        "ns": ns,
        "error_ns": 0,
    }
    value.update(overrides)
    return value


def fixture():
    times = {
        (0, 1): {"engine": 1_000_000, "send": 1_001_000, "receive": 1_002_000},
        (1, 7): {"engine": 4_000_000, "send": 4_002_000, "receive": 4_005_000},
    }
    marks = []
    for pair, groups in times.items():
        for kind, ns in groups.items():
            marks.append(mark(kind, *pair, ns, f"{kind}-{pair[1]}"))
    return {
        "request_id": "fixture-request",
        "generation": "fixture-generation",
        "clock_id": "fixture-clock",
        "lost": 0,
        "gaps": 0,
        "coverage_complete": True,
        "marks": marks,
    }


class GroupEdge621Tests(unittest.TestCase):
    def reject(self, change, reason):
        record = fixture()
        change(record)
        with self.assertRaisesRegex(ValueError, reason):
            decompose(record)

    def test_exact_boundary_decomposition(self):
        result = decompose(fixture())
        self.assertEqual(result["status"], "decomposed")
        self.assertEqual(result["visible_gap_ns"]["observed_ns"], 3_003_000)
        self.assertEqual(result["generation_side_ns"]["observed_ns"], 3_000_000)
        self.assertEqual(result["emission_delay_delta_ns"]["observed_ns"], 1_000)
        self.assertEqual(result["transport_delay_delta_ns"]["observed_ns"], 2_000)
        for key in ("visible_gap_ns", "generation_side_ns", "emission_delay_delta_ns",
                    "transport_delay_delta_ns"):
            row = result[key]
            self.assertEqual(row["lower_ns"], row["observed_ns"])
            self.assertEqual(row["upper_ns"], row["observed_ns"])
        rendered = repr(result)
        for private in ("fixture-request", "fixture-generation", "engine-1", "client-7"):
            self.assertNotIn(private, rendered)

    def test_clock_errors_produce_conservative_bounds(self):
        def change(record):
            for row in record["marks"]:
                row["error_ns"] = 5
        record = fixture()
        change(record)
        result = decompose(record)
        self.assertEqual(result["generation_side_ns"]["lower_ns"], 2_999_990)
        self.assertEqual(result["generation_side_ns"]["upper_ns"], 3_000_010)
        self.assertEqual(result["emission_delay_delta_ns"]["lower_ns"], 980)
        self.assertEqual(result["emission_delay_delta_ns"]["upper_ns"], 1_020)
        self.assertEqual(result["transport_delay_delta_ns"]["lower_ns"], 1_980)
        self.assertEqual(result["transport_delay_delta_ns"]["upper_ns"], 2_020)
        self.assertEqual(result["visible_gap_ns"]["lower_ns"], 3_002_990)
        self.assertEqual(result["visible_gap_ns"]["upper_ns"], 3_003_010)

    def test_same_client_gap_can_have_opposite_generation_attribution(self):
        first = fixture()
        second = fixture()
        second["marks"][3]["ns"] = 1_100_000
        second["marks"][4]["ns"] = 4_003_000
        left, right = decompose(first), decompose(second)
        self.assertEqual(left["visible_gap_ns"], right["visible_gap_ns"])
        self.assertEqual(left["generation_side_ns"]["observed_ns"], 3_000_000)
        self.assertEqual(right["generation_side_ns"]["observed_ns"], 100_000)
        self.assertNotEqual(left["emission_delay_delta_ns"], right["emission_delay_delta_ns"])

    def test_identity_clock_order_and_error_are_mandatory(self):
        self.reject(lambda r: r["marks"][0].update(request_id="other"), "identity")
        self.reject(lambda r: r["marks"][0].update(generation="stale"), "identity")
        self.reject(lambda r: r["marks"][0].update(clock_id="other"), "clock")
        self.reject(lambda r: r["marks"][0].update(error_ns=None), "error_ns")
        self.reject(lambda r: r["marks"][0].update(ns=-1), "mark ns")
        self.reject(lambda r: r["marks"][1].update(ns=999_999), "mark order")
        def out_of_order(record):
            for index, ns in ((3, 900_000), (4, 901_000), (5, 902_000)):
                record["marks"][index]["ns"] = ns
        self.reject(out_of_order, "boundary order")

    def test_grouping_skips_loss_and_ambiguity_are_rejected(self):
        self.reject(lambda r: r["marks"][3].update(to_tokens=9), "boundary mark")
        self.reject(lambda r: r["marks"][0].update(from_tokens=False), "token boundary")
        self.reject(lambda r: r["marks"][0].update(semantics="callback-range"), "semantics")
        self.reject(lambda r: r["marks"][0].update(source="kernel-name"), "source")
        self.reject(lambda r: r["marks"][1].update(event_id=r["marks"][0]["event_id"]),
                    "reused event")
        self.reject(lambda r: r.update(lost=1), "incomplete")
        self.reject(lambda r: r.update(gaps=1), "incomplete")
        self.reject(lambda r: r.update(coverage_complete=False), "incomplete")
        self.reject(lambda r: r["marks"].pop(), "six")
        self.reject(lambda r: r["marks"].append(dict(r["marks"][0])), "six")

    def test_r43_and_dspark_marks_work_without_obs(self):
        for source in ("r43", "dspark"):
            with self.subTest(source=source):
                record = fixture()
                for row in record["marks"]:
                    if row["kind"] == "engine":
                        row["source"] = source
                result = decompose(record)
                self.assertEqual(result["status"], "decomposed")
                self.assertIn("no individual-token or GPU causality", result["scope"])


if __name__ == "__main__":
    unittest.main()
