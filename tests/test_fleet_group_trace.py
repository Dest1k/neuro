"""Synthetic fixture and deterministic contract checks. No runtimes or services."""

import json
import subprocess
import sys
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fleet_group_trace as gt

if not __debug__:
    raise RuntimeError("Assertions required")

BASE = Path(__file__).resolve().parents[1]
MS = 1_000_000
RUN = "fixture.one"
# Independent scenario ledger, not computed from either stream.
SPECS = [
    ("alpha", 1, 5, 3, 17, 11, 9, "string", "length", "A"),
    ("beta", 1, 3, 3, 9, 6, 6, "stop", "stop", "B"),
    ("alpha", 2, 2, 2, 6, 4, 4, "stop", "stop", "C"),
    ("gamma", 1, 3, 3, 6, 6, 3, "gone", "cancel", "D"),
]

# Clock offset, generation, attempt, step, M, S, engine decision, binding, NaNs.
ENGINE = [
    (1, "alpha", 1, 1, 0, 0, "empty", "A", None),
    (2, "beta", 1, 1, 2, 2, "run", "B", 0),
    (3, "alpha", 1, 2, 1, 1, "run", "A", 0),
    (4, "gamma", 1, 1, 1, 1, "run", "D", 0),
    (6, "beta", 1, 2, 3, 3, "run", "B", 0),
    (7, "alpha", 1, 3, 4, 0, "drop", "A", None),
    (8, "gamma", 1, 2, 2, 2, "run", "D", 0),
    (10, "beta", 1, 3, 4, 1, "stop", "B", 0),
    (12, "alpha", 1, 4, 6, 6, "run", "A", 0),
    (16, "gamma", 1, 3, 3, 3, "run", "D", 0),
    (22, "alpha", 1, 5, 6, 4, "length", "A", 0),
    (24, "alpha", 2, 1, 2, 2, "run", "C", 0),
    (28, "alpha", 2, 2, 4, 2, "stop", "C", 0),
]

# Separate processor order and clock, seen, F, actual outcome, binding, string match.
PROCESSOR = [
    (1, "beta", 1, 1, 2, 2, "run", "B", False),
    (5, "alpha", 1, 2, 1, 1, "run", "A", False),
    (6, "gamma", 1, 1, 1, 1, "run", "D", False),
    (9, "beta", 1, 2, 3, 3, "run", "B", False),
    (10, "gamma", 1, 2, 2, 2, "run", "D", False),
    (11, "alpha", 1, 4, 6, 6, "run", "A", False),
    (15, "beta", 1, 3, 1, 1, "stop", "B", False),
    (19, "gamma", 1, 3, 3, None, "gone", "D", None),
    (26, "alpha", 1, 5, 4, 2, "stop", "A", True),
    (30, "alpha", 2, 1, 2, 2, "run", "C", False),
    (33, "alpha", 2, 2, 2, 2, "stop", "C", False),
]


def pack(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def digest(raw):
    return sha256(raw).hexdigest()


def fixture():
    keys = [
        "generation",
        "attempt",
        "steps",
        "observations",
        "total_m",
        "total_s",
        "usage_f",
        "final",
        "engine_close",
        "binding",
    ]
    book = {
        "schema": "grouptrace.synthetic.control.v2",
        "capture": RUN,
        "series": [dict(zip(keys, row, strict=True)) for row in SPECS],
    }
    streams = []
    for role, schedule, origin, n, names in [
        ("engine", ENGINE, 4000, 13, ("m", "s", "num_nans_in_logits")),
        ("processor", PROCESSOR, 90_000_000, 11, ("seen", "f", "string_matched")),
    ]:
        ident = {"instance": role + ".boot1.process1", "clock": role + ".monotonic.epoch1"}
        book[role] = dict(
            **ident,
            records=n,
            lost=0,
            breaks=0,
            start_ns=origin * MS,
            end_ns=(origin + 35) * MS,
            max_gap_ns=12 * MS,
        )
        rows = [
            dict(
                **ident,
                capture=RUN,
                role=role,
                seq=i,
                ns=(origin + t) * MS,
                generation=g,
                attempt=a,
                step=k,
                outcome=state,
                binding=binding,
                **{names[0]: x, names[1]: y, names[2]: observation},
            )
            for i, (t, g, a, k, x, y, state, binding, observation) in enumerate(schedule, 1)
        ]
        streams.append(rows)
    return book, *streams


def seal(book, left, right):
    # Test fixture only. Altered examples are deliberately re-sealed to exercise
    # semantic checks beyond transport integrity. Counts and totals stay external.
    book = deepcopy(book)
    engine, processor = pack(left), pack(right)
    book["engine"]["sha256"] = digest(engine)
    book["processor"]["sha256"] = digest(processor)
    return pack(book), engine, processor


CONTROL_SHA256 = "8ce3281c2d9caeb07b93d4a7facb31254b11e6687c9a4d12905f616009d4ecff"


def diagnose(blobs, pin=None):
    return gt.diagnose(*blobs, trusted_sha256=pin if pin is not None else digest(blobs[0]))


def invalid(results, name, blobs, why, pin=None):
    try:
        diagnose(blobs, pin)
    except gt.Invalid as exc:
        assert str(exc) == why, (name, exc)
        results[name] = "capture/" + why
    else:
        raise AssertionError(name)


def edit(*changes):
    book, left, right = fixture()
    sets = {
        "b": [book],
        "e": left,
        "p": right,
        "plan": book["series"],
        "seals": [book["engine"], book["processor"]],
    }
    for where, index, changed in changes:
        sets[where][index].update(changed)
    return seal(book, left, right)


def excluded(results, name, blobs, why, target=("alpha", 1)):
    report = diagnose(blobs)
    assert all(set(r) == {"generation", "attempt", "reason"} for r in report["incomplete"])
    assert {gt.key(r): r["reason"] for r in report["incomplete"]} == {
        ("gamma", 1): "gone",
        target: why,
    }, name
    assert {gt.key(r) for r in report["complete"]} == {("alpha", 1), ("alpha", 2), ("beta", 1)} - {
        target
    }, name
    results[name] = "series/" + why


def positive(results, FILES):
    assert digest(FILES[0]) == CONTROL_SHA256
    report = diagnose(FILES, CONTROL_SHA256)
    assert report["incomplete"] == [{"generation": "gamma", "attempt": 1, "reason": "gone"}]
    a, b, retry = report["complete"]
    for row, identity, eg, pg in [
        (a, ("alpha", 1), {9: 1, 10: 1}, {6: 1, 15: 1}),
        (b, ("beta", 1), {4: 2}, {8: 1, 6: 1}),
        (retry, ("alpha", 2), {4: 1}, {3: 1}),
    ]:
        assert gt.key(row) == identity
        for stage, counts in [("engine_groups", eg), ("processor_groups", pg)]:
            stat = row[stage]
            assert stat["group_pause_counts_ns"] == {gap * MS: n for gap, n in counts.items()}
            assert stat["group_pairs"] == sum(counts.values()) == stat["nonempty_groups"] - 1
    assert (a["empty_steps"], a["dropped_steps"], a["total_m"], a["total_s"], a["total_f"]) == (
        1,
        1,
        17,
        11,
        9,
    )
    assert a["engine_groups"]["group_width_counts"] == {1: 1, 6: 1, 4: 1}
    assert a["processor_groups"]["group_width_counts"] == {1: 1, 6: 1, 2: 1}
    results["interleaved_retry_sparse_double_cut_gone"] = "observed"
    for role, delta in [("engine", 10**17), ("processor", -89_999_000 * MS)]:
        book, left, right = fixture()
        for row in left if role == "engine" else right:
            row["ns"] += delta
        for edge in ("start_ns", "end_ns"):
            book[role][edge] += delta
        assert diagnose(seal(book, left, right)) == report
        results[role + "_origin_translation"] = "unchanged"
    # All positions of the last group are trimmed. Only one nonempty processor group.
    zero = diagnose(
        edit(
            ("p", 10, {"f": 0, "outcome": "stop", "string_matched": True}),
            ("plan", 2, {"usage_f": 2, "final": "string"}),
        )
    )["complete"][2]
    assert zero["processor_groups"]["group_pause_counts_ns"] == {}
    assert zero["engine_groups"]["group_pause_counts_ns"] == {4 * MS: 1}
    results["zero_final_width"] = "one_group_no_pair"
    book, left, right = fixture()
    left[10].update(outcome="run", m=4)
    book["series"][0].update(total_m=15, engine_close="pending")
    excluded(results, "pending_string_close", seal(book, left, right), "engine_close")
    book["series"][0]["engine_close"] = "string_cancel"
    assert diagnose(seal(book, left, right))["complete"][0]["final"] == "string"
    results["confirmed_string_close"] = "observed"
    # Identical local steps and ordinals on another boot form a separate capture.
    book, left, right = fixture()
    book["capture"] = "fixture.two"
    for role, rows in (("engine", left), ("processor", right)):
        identity = {"instance": role + ".boot2.process1", "clock": role + ".monotonic.epoch2"}
        book[role].update(identity)
        for row in rows:
            row.update(capture=book["capture"], **identity)
    fresh = diagnose(seal(book, left, right))
    assert fresh["capture"] != report["capture"] and fresh["complete"] == report["complete"]
    results["restart_separate_capture"] = "separate"


def source_tests(results, FILES):
    book, e, p = fixture()
    control, left, right = FILES
    invalid(results, "untrusted_control", FILES, "digest", "0" * 64)
    invalid(results, "swapped_files", (control, right, left), "digest")
    invalid(results, "tail_transport", (control, left, pack(p[:-1])), "digest")
    invalid(results, "last_engine", seal(book, e[:-1], p), "stream_count")
    invalid(results, "last_processor", seal(book, e, p[:-1]), "stream_count")
    invalid(results, "tail_both", seal(book, e[:-1], p[:-1]), "stream_count")
    invalid(results, "entire_retry_gone", seal(book, e[:-2], p[:-2]), "stream_count")
    invalid(results, "duplicate_field", (b'{"x":0,"x":1}', left, right), "encoding")
    invalid(results, "duplicate_record", seal(book, e[:1] + [e[0]] + e[2:], p), "source_sequence")
    invalid(results, "write_order", seal(book, e, [p[1], p[0]] + p[2:]), "source_sequence")
    # Even rewritten local seals cannot replace the independent list of attempts.
    book["engine"]["records"] -= 2
    book["processor"]["records"] -= 2
    book["engine"]["end_ns"] -= 6 * MS
    book["processor"]["end_ns"] -= 6 * MS
    excluded(
        results, "missing_planned_retry", seal(book, e[:-2], p[:-2]), "series_count", ("alpha", 2)
    )
    for name, where, i, update, why in [
        ("restart_inside", "e", 8, {"instance": "engine.boot2.process1"}, "source"),
        ("clock_epoch", "p", 8, {"clock": "processor.epoch2"}, "source"),
        ("role", "p", 0, {"role": "engine"}, "source"),
        ("old_capture", "p", 9, {"capture": "fixture.zero"}, "source"),
        ("unknown_generation", "e", 8, {"generation": "unknown"}, "unknown_series"),
        ("source_hole", "p", 6, {"seq": 8}, "source_sequence"),
        ("duplicate_plan", "plan", 2, {"attempt": 1}, "plan_key"),
        ("clock_reversed", "e", 4, {"ns": e[3]["ns"] - 1}, "local_clock"),
        ("clock_tie", "p", 5, {"ns": p[4]["ns"]}, "local_clock"),
        ("external_break", "seals", 1, {"breaks": 1}, "loss_or_clock_break"),
        ("external_loss", "seals", 0, {"lost": 1}, "loss_or_clock_break"),
        ("clock_forward_gap", "seals", 1, {"max_gap_ns": 6 * MS}, "local_clock"),
        ("clock_tail_gap", "seals", 0, {"end_ns": e[-1]["ns"] + 13 * MS}, "clock_tail"),
        ("bool_width", "e", 2, {"m": True}, "integer"),
        ("negative_width", "p", 4, {"f": -1}, "integer"),
        ("float_clock", "p", 8, {"ns": 1.5}, "integer"),
        ("extra_field", "e", 1, {"other": 0}, "fields"),
    ]:
        invalid(results, name, edit((where, i, update)), why)
    book, e, p = fixture()
    book["processor"]["clock"] = book["engine"]["clock"]
    for item in p:
        item["clock"] = book["processor"]["clock"]
    invalid(results, "alias_clocks", seal(book, e, p), "source_alias")


def series_tests(results):
    for name, where, i, update, why in [
        ("missing_zero_mark", "e", 0, {"m": 1}, "zero_step"),
        ("unmarked_drop", "e", 5, {"outcome": "run"}, "engine_outcome"),
        ("drop_nonzero", "e", 5, {"s": 1}, "zero_step"),
        ("engine_step_duplicate", "e", 8, {"step": 3}, "engine_step"),
        ("processor_step_duplicate", "p", 8, {"step": 4}, "processor_step"),
        ("processor_step_gap", "p", 1, {"step": 3}, "processor_step"),
        ("seen_not_s", "p", 8, {"seen": 6}, "processor_width"),
        ("s_exceeds_m", "e", 8, {"m": 3}, "engine_width"),
        ("f_exceeds_seen", "p", 8, {"f": 5}, "processor_width"),
        ("dspark_width", "e", 10, {"m": 7}, "engine_width"),
        ("unexplained_engine_cut", "e", 2, {"m": 3}, "unexplained_engine_cut"),
        ("unexplained_front_cut", "p", 5, {"f": 4}, "processor_outcome"),
        ("engine_error_nonempty", "e", 10, {"outcome": "error"}, "engine_outcome"),
        ("engine_cancel", "e", 10, {"outcome": "cancel", "s": 0}, "engine_outcome"),
        ("processor_gone", "p", 8, {"outcome": "gone", "f": 0}, "processor_outcome"),
        ("processor_cancel", "p", 8, {"outcome": "cancel"}, "processor_outcome"),
        ("processor_error", "p", 8, {"outcome": "error"}, "processor_outcome"),
        (
            "step_after_local_end",
            "p",
            1,
            {"outcome": "stop", "string_matched": True},
            "after_terminal",
        ),
        ("external_cancel", "plan", 0, {"final": "cancel"}, "cancel"),
        ("external_error", "plan", 0, {"final": "error"}, "error"),
        ("external_final", "plan", 0, {"final": "length"}, "terminal"),
        ("wrong_terminal_engine", "plan", 0, {"engine_close": "stop"}, "engine_close"),
        ("external_m", "plan", 0, {"total_m": 16}, "totals"),
        ("external_s", "plan", 0, {"total_s": 12}, "totals"),
        ("external_usage", "plan", 0, {"usage_f": 11}, "totals"),
    ]:
        excluded(results, name, edit((where, i, update)), why)
    # Processor count may be closed but its last observation is missing.
    b, e, p = fixture()
    b["processor"]["records"] -= 1
    excluded(results, "processor_tail_resealed", seal(b, e, p[:-1]), "series_count", ("alpha", 2))
    b["series"][2]["observations"] -= 1
    excluded(results, "engine_orphan", seal(b, e, p[:-1]), "missing_processor", ("alpha", 2))
    # Reuse of the same generation name does not license a cross-attempt join.
    blobs = edit(("p", 9, {"attempt": 1}))
    report = diagnose(blobs)
    assert [gt.key(r) for r in report["complete"]] == [("beta", 1)]
    assert {gt.key(r): r["reason"] for r in report["incomplete"]} == {
        ("alpha", 1): "series_count",
        ("alpha", 2): "series_count",
        ("gamma", 1): "gone",
    }
    results["retry_mixed"] = "two_series_excluded"
    # Two equal-width groups with step numbers swapped must not pair by width.
    excluded(
        results,
        "swapped_equal_width",
        edit(("p", 9, {"step": 2}), ("p", 10, {"step": 1})),
        "processor_step",
        ("alpha", 2),
    )
    excluded(
        results,
        "no_terminal",
        edit(
            ("p", 8, {"outcome": "run", "f": 4, "string_matched": False}),
            ("e", 10, {"outcome": "run", "m": 4}),
        ),
        "terminal",
    )
    excluded(results, "mutated_m_alias", edit(("e", 10, {"m": 4})), "totals")
    direct = diagnose(
        edit(
            ("p", 8, {"outcome": "length", "f": 4, "string_matched": False}),
            ("plan", 0, {"final": "length", "usage_f": 11}),
        )
    )
    assert direct["complete"][0]["final"] == "length"
    results["length_no_front_cut"] = "observed"


def run_matrix():
    results = {}
    files = seal(*fixture())
    positive(results, files)
    source_tests(results, files)
    series_tests(results)
    return {"count": len(results), "cases": results}


def example():
    return diagnose(seal(*fixture()), CONTROL_SHA256)


def render(obj):
    return (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode()


class GroupTraceTests(unittest.TestCase):
    def test_reference_example_and_matrix(self):
        matrix = run_matrix()
        self.assertEqual(matrix["count"], 68)
        self.assertEqual(
            digest(render(matrix)),
            "a1b8ff4e97b780ece6bd6b82c815ef1de5629373d4948b3358324ebb1bba95a5",
        )
        self.assertEqual(
            digest(render(example())),
            "fbe4858b8787982bb722082688322bd66a3c83cf532934963a9682915b2d8789",
        )

    def test_closed_files(self):
        with TemporaryDirectory() as tmp:
            argv = [
                sys.executable,
                "-IBS",
                "-Werror",
                str(BASE / "tools/fleet_group_trace.py"),
                CONTROL_SHA256,
            ]
            for name, blob in zip(
                ["control", "engine", "processor"], seal(*fixture()), strict=True
            ):
                path = Path(tmp) / name
                path.write_bytes(blob)
                argv.append(str(path))
            output = subprocess.run(argv, capture_output=True, check=True, timeout=10)
            self.assertEqual(output.stdout, render(example()))
            path.write_bytes(blob[:-1])
            bad = subprocess.run(argv, capture_output=True, check=False, timeout=10)
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(bad.stdout, b"")
            self.assertIn(b"digest", bad.stderr)

    def test_finalstep_error_survives_string_match(self):
        cases = json.loads((BASE / "reports/r43-finalstep-20261219.json").read_bytes())["examples"]
        for name, why in [
            ("two_cuts", None),
            ("corrupt", "corrupt_logits"),
            ("masked_error", "engine_outcome"),
        ]:
            with self.subTest(name=name):
                h = cases[name]
                book, left, right = fixture()
                left[10].update(
                    m=h["raw"],
                    s=h["scheduler_width"],
                    outcome=h["engine_reason"],
                    num_nans_in_logits=h["num_nans_in_logits"],
                )
                right[8].update(
                    seen=h["scheduler_width"],
                    f=h["frontend_width"],
                    string_matched=h["string_matched"],
                    outcome=h["queue_reason"],
                )
                book["series"][0].update(
                    total_s=7 + h["scheduler_width"], engine_close=h["engine_reason"]
                )
                blobs = seal(book, left, right)
                if why is None:
                    self.assertEqual(diagnose(blobs), example())
                else:
                    excluded({}, name, blobs, why)

    def test_unknown_corrupt_or_contradictory_observations(self):
        for where, index, update, why in [
            ("e", 2, {"num_nans_in_logits": 1}, "corrupt_logits"),
            ("e", 10, {"num_nans_in_logits": None}, "unobserved_logits"),
            ("p", 8, {"string_matched": False}, "processor_outcome"),
            ("p", 8, {"outcome": "length"}, "processor_outcome"),
            ("p", 8, {"string_matched": None}, "processor_outcome"),
            ("p", 8, {"f": None}, "processor_width"),
        ]:
            with self.subTest(update=update):
                excluded({}, where, edit((where, index, update)), why)
        for where, index, update in [
            ("e", 2, {"num_nans_in_logits": False}),
            ("p", 8, {"string_matched": 1}),
            ("plan", 2, {"binding": "A"}),
            ("b", 0, {"schema": "grouptrace.synthetic.control.v1"}),
        ]:
            with self.subTest(update=update), self.assertRaises(gt.Invalid):
                diagnose(edit((where, index, update)))

    def test_early_failure_does_not_remove_other_attempts(self):
        for outcome in ("error", "cancel", "gone", "stop"):
            book, left, right = fixture()
            book["series"].append(
                {
                    "generation": "early",
                    "attempt": 1,
                    "binding": "E",
                    "final": outcome,
                    "engine_close": outcome,
                    "steps": 0,
                    "observations": 0,
                    "total_m": 0,
                    "total_s": 0,
                    "usage_f": 0,
                }
            )
            report = diagnose(seal(book, left, right))
            self.assertEqual(report["complete"], example()["complete"])
            self.assertEqual(
                report["incomplete"][-1],
                {
                    "generation": "early",
                    "attempt": 1,
                    "reason": outcome if outcome != "stop" else "no_output",
                },
            )
        book["series"][-1].update(final="cancel", usage_f=1)
        self.assertEqual(
            diagnose(seal(book, left, right))["incomplete"][-1]["reason"], "empty_attempt_totals"
        )

    def test_gone_without_processor_sample(self):
        book, left, right = fixture()
        del right[7]
        for seq, row in enumerate(right, 1):
            row["seq"] = seq
        book["processor"]["records"] -= 1
        book["series"][3]["observations"] -= 1
        self.assertEqual(diagnose(seal(book, left, right)), example())

    def test_no_retained_output(self):
        book, left, right = fixture()
        left.pop()
        right.pop()
        for source in ("engine", "processor"):
            book[source]["records"] -= 1
        left[-1]["outcome"] = "stop"
        right[-1].update(f=0, outcome="stop", string_matched=True)
        book["series"][2].update(
            steps=1, observations=1, total_m=2, total_s=2, usage_f=0, final="string"
        )
        excluded({}, "zero", seal(book, left, right), "no_output", ("alpha", 2))

    def test_same_width_swap_between_overlapping_attempts(self):
        book, left, right = fixture()
        spec = book["series"][2]
        book["series"] = [dict(spec, attempt=1, binding="A"), spec]

        def overlap(source, rows):
            seal_info = book[source]
            start = seal_info["start_ns"]
            seal_info.update(records=4, end_ns=start + 9 * MS)
            return [
                dict(
                    rows[-2 + step],
                    seq=i + 1,
                    attempt=attempt,
                    binding=binding,
                    ns=start + tick * MS,
                )
                for i, (step, attempt, binding, tick) in enumerate(
                    [(0, 1, "A", 1), (0, 2, "C", 3), (1, 1, "A", 6), (1, 2, "C", 7)]
                )
            ]

        left = overlap("engine", left)
        right = overlap("processor", right)
        good = diagnose(seal(book, left, right))
        self.assertEqual(
            [x["processor_groups"]["group_pause_counts_ns"] for x in good["complete"]],
            [{5 * MS: 1}, {4 * MS: 1}],
        )
        for rows in (left, right):
            swapped = deepcopy(rows)
            swapped[0]["attempt"], swapped[1]["attempt"] = 2, 1
            invalid = diagnose(
                seal(book, swapped, right) if rows is left else seal(book, left, swapped)
            )
            self.assertEqual(invalid["complete"], [])
            self.assertEqual(
                [row["reason"] for row in invalid["incomplete"]], ["attempt_binding"] * 2
            )

    def test_collision_in_failed_attempt_also_taints_the_owner(self):
        for stream, index in (("e", 9), ("p", 7)):
            with self.subTest(stream=stream):
                report = diagnose(edit((stream, index, {"binding": "A"})))
                self.assertEqual(
                    [gt.key(r) for r in report["complete"]], [("beta", 1), ("alpha", 2)]
                )
                self.assertEqual(
                    report["incomplete"],
                    [
                        {"generation": generation, "attempt": 1, "reason": "attempt_binding"}
                        for generation in ("alpha", "gamma")
                    ],
                )

    def test_diagnostics_cannot_replace_token_events(self):
        if __package__:
            from . import test_fleet_server_evidence as server
        else:
            sys.path.insert(0, str(BASE / "tests"))
            import test_fleet_server_evidence as server
        trial = server.ServerEvidenceTests()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        for pin, scope in [
            (None, "server_evidence_missing"),
            (server.write_evidence(trial.path, render(example())), "server_evidence_invalid"),
        ]:
            result = trial.evaluate(pin)
            self.assertEqual(result["qualification_scope"], scope)
            self.assertFalse(result["qualified"])
            for arm in ("baseline", "controlled"):
                self.assertEqual(result[arm]["server_itl_ms"]["n"], 0)


if __name__ == "__main__":
    if sys.argv[1:] in (["--example"], ["--matrix"]):
        sys.stdout.buffer.write(render(example() if sys.argv[1] == "--example" else run_matrix()))
    else:
        unittest.main()
