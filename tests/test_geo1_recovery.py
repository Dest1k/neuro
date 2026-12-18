"""GEO1 evidence checks without a compiler. Real roots and proofs are checked by the CLI."""

import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from experiments.gb202 import geo1_recovery as geo
from replay_pool import Job, ReplayError
from replay_recovery import RecoveryPhase


def side(anchor, width, dimension, root):
    return {
        "root_hex": root,
        "row_indices": list(range(anchor, anchor + width)),
        "total_leaves": dimension * 4,
        "leaf_indices": list(range(4 * anchor, 4 * (anchor + width))),
    }


def proof(shape):
    rows, cols = shape
    return {
        "m": rows,
        "n": cols,
        "a": side(rows - 8, 8, rows, "aa" * 32),
        "bt": side(cols - 16, 16, cols, "bb" * 32),
    }


def observe(decoded, verified=True, expected=None):
    roots = {"commitment_a": "aa" * 32, "commitment_b": "bb" * 32}
    expected = expected or geo.GEO1
    with patch.object(geo, "expected_commitments", return_value=roots) as oracle:
        obs = geo.geometry_observation(decoded, {}, 1, expected, verified)
        oracle.assert_called_once_with({}, 1, decoded["m"], decoded["n"], None)
        return obs


def phase(active, positions):
    works = [
        {"work_id": key, "next_attempt": value} for key, value in positions.items()
    ]
    return {
        "events": [{"event": "journal_bound", "work_id": active}],
        "native_report": {"journal": {"works": works}},
    }


class GeometryChecks(unittest.TestCase):
    def test_last_tile_and_verifier_are_independent(self):
        data = proof(geo.GEO1)
        obs = observe(data)
        geo.require_valid_geometry(obs)
        self.assertEqual(obs["observed_tile"], {"row": 1528, "col": 6000})
        with self.assertRaisesRegex(geo.GeoRecoveryError, "verifier"):
            geo.require_valid_geometry(observe(data, False))

    def test_wrong_root_rows_or_tree_rejected(self):
        for name, field, value in (
            ("a", "root_hex", "00" * 32),
            ("bt", "root_hex", "00" * 32),
            ("a", "row_indices", list(range(1536, 1544))),
            ("bt", "row_indices", list(range(6001, 6017))),
            ("a", "total_leaves", 512),
            ("bt", "total_leaves", 20480),
            ("a", "leaf_indices", list(range(32))),
            ("bt", "leaf_indices", list(range(64))),
        ):
            with (
                self.subTest(side=name, field=field),
                self.assertRaises(geo.GeoRecoveryError),
            ):
                data = proof(geo.GEO1)
                data[name][field] = value
                geo.require_valid_geometry(observe(data))

    def test_expected_rejection_requires_the_exact_mismatch(self):
        obs = observe(proof(geo.SMALL))
        with self.assertRaisesRegex(
            geo.GeoRecoveryError, "observed.*128.*6016"
        ) as failure:
            geo.require_valid_geometry(obs)
        result = {"passed": False, "error": str(failure.exception)}
        geo.check_negative(result, [obs])
        for invalid in (
            dict(result, passed=True),
            dict(result, cleanup_error="timeout"),
            dict(result, error=geo.GEO_ERROR + " unrelated"),
        ):
            with self.assertRaises(ReplayError):
                geo.check_negative(invalid, [obs])
        for invalid in (
            [],
            [obs, obs],
            [observe(proof(geo.GEO1))],
            [observe(proof(geo.ALTERNATE))],
            [dict(obs, commitments_match=False)],
            [dict(obs, tile_valid=False)],
            [dict(obs, official_verified=False)],
        ):
            with self.assertRaises(ReplayError):
                geo.check_negative(result, invalid)


class RecoveryChecks(unittest.TestCase):
    def test_shapes_and_positions(self):
        self.assertEqual(RecoveryPhase.panel_shape, (128, 128))
        job = Job("geo1", "00" * 76)
        plan = geo.scenario_plan("shape_change", job)
        self.assertEqual(
            [p.shape for p in plan], [(1536, 6016), (256, 256), (1536, 6016)]
        )
        self.assertEqual([p.phase.wire_attempts for p in plan], [(0,), (0,), (1,)])
        self.assertEqual(plan[-1].phase.outcomes, {"accepted": 3})
        negative = geo.scenario_plan("negative_128", job)[0]
        self.assertEqual(negative.shape, geo.SMALL)
        self.assertEqual(negative.expected_shape, geo.GEO1)

    def test_shape_switch_preserves_both_positions(self):
        first = phase(1, {1: 1})
        other = phase(2, {1: 1, 2: 1})
        back = phase(1, {1: 2, 2: 1})
        geo.check_restart("shape_change", [first, other, back])
        for invalid in (
            [first, phase(2, {2: 1}), back],
            [first, other, phase(1, {1: 2, 2: 0})],
            [first, other, phase(3, {3: 2, 2: 1})],
            [first, other, phase(1, {1: 2, 2: True})],
        ):
            with self.assertRaises(ReplayError):
                geo.check_restart("shape_change", invalid)

    def test_dual_is_opt_in_and_resumes_both_widths(self):
        job = Job("geo1-dual", "00" * 76)
        self.assertEqual(len(geo.SCENARIOS), 6)
        self.assertFalse(set(geo.DUAL_SCENARIOS).intersection(geo.SCENARIOS))
        for name, pair, loss in (
            ("dual_shape_change", [geo.BASELINE, geo.GEO1], False),
            ("dual_uncertain", [geo.GEO1, geo.BASELINE], True),
        ):
            plan = geo.scenario_plan(name, job)
            self.assertEqual([p.shape for p in plan], pair * 2)
            self.assertEqual(
                [p.phase.wire_attempts for p in plan], [(0,), (0,), (1,), (1,)]
            )
            self.assertEqual(
                plan[0].phase.acknowledgement,
                "kill_after_receive" if loss else "accept",
            )
            self.assertEqual(
                plan[-1].phase.outcomes,
                {"accepted": 3, "uncertain": 1} if loss else {"accepted": 4},
            )
        (negative,) = geo.scenario_plan("dual_wrong_shape", job)
        self.assertEqual(
            (negative.shape, negative.expected_shape), (geo.GEO1, geo.BASELINE)
        )

    def test_dual_negative_requires_actual_compact_mismatch(self):
        obs = observe(proof(geo.GEO1), expected=geo.BASELINE)
        with self.assertRaisesRegex(
            geo.GeoRecoveryError, "observed.*6016.*5120"
        ) as failure:
            geo.require_valid_geometry(obs)
        result = {"passed": False, "error": str(failure.exception)}
        geo.check_negative(result, [obs], geo.BASELINE, geo.GEO1)
        for invalid in [
            dict(obs, commitments_match=False),
            dict(obs, official_verified=False),
            dict(obs, observed_shape=list(geo.SMALL)),
        ]:
            with self.assertRaises(ReplayError):
                geo.check_negative(result, [invalid], geo.BASELINE, geo.GEO1)

    def test_dual_counters_and_independent_signal_roots(self):
        from replay_recovery import OUTCOMES

        rows = []
        for i, (work, positions, last) in enumerate(
            (
                (1, {}, ()),
                (2, {1: 1, 2: 1}, (1, 2)),
                (1, {1: 2, 2: 1}, (3, 2)),
                (2, {1: 2, 2: 2}, (3, 4)),
            )
        ):
            p = phase(work, positions)
            p["events"][0].update(connection=i + 1, next_attempt=i // 2, resumed=i >= 2)
            p["submitted_proofs"] = [
                {
                    "job_id": "job",
                    "header_sha256": "header",
                    "target_be_hex": "target",
                    "proof_sha256": str(i),
                    "proof_shape": list(geo.GEO1 if work == 1 else geo.BASELINE),
                    "expected_attempt_index": i // 2,
                    "proof_signal_commitment_a": str(i // 2),
                    "proof_signal_commitment_b": str(work),
                    "synthetic_peer_accepted": True if i else None,
                }
            ]
            if i:
                j = p["native_report"]["journal"]
                j.update(
                    enabled=True,
                    poisoned=False,
                    connections=i + 1,
                    attempts_consumed=i + 1,
                    outcomes=dict(dict.fromkeys(OUTCOMES, 0), accepted=i, uncertain=1),
                )
                for entry, n in zip(j["works"], last, strict=True):
                    entry["last_connection"] = n
            else:
                del p["native_report"]
            rows.append(p)
        geo.check_restart("dual_uncertain", rows)
        for path, replacement in (
            ((0, "submitted_proofs", 0, "synthetic_peer_accepted"), True),
            ((1, "events", 0, "work_id"), 1),
            ((1, "native_report", "journal", "outcomes", "uncertain"), True),
            ((2, "events", 0, "next_attempt"), 0),
            ((2, "native_report", "journal", "works", 1, "next_attempt"), 2),
            ((2, "native_report", "journal", "works", 1, "last_connection"), 3),
            ((2, "submitted_proofs", 0, "proof_sha256"), "0"),
            ((3, "submitted_proofs", 0, "proof_signal_commitment_a"), "0"),
            ((3, "submitted_proofs", 0, "proof_signal_commitment_b"), "1"),
            ((3, "submitted_proofs", 0, "proof_shape"), list(geo.GEO1)),
            ((3, "submitted_proofs", 0, "header_sha256"), "changed"),
        ):
            invalid = deepcopy(rows)
            parent = invalid
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = replacement
            with self.subTest(path=path), self.assertRaises(ReplayError):
                geo.check_restart("dual_uncertain", invalid)
        rows[-1]["native_report"]["journal"]["outcomes"].update(accepted=4, uncertain=0)
        with self.assertRaises(ReplayError):
            geo.check_restart("dual_uncertain", rows)

    def test_resume_binds_same_work_after_unknown_submission(self):
        interrupted = phase(1, {})
        del interrupted["native_report"]
        geo.check_restart("uncertain_no_repeat", [interrupted, phase(1, {1: 2})])
        for resumed in (phase(2, {2: 2}), phase(1, {1: 1})):
            with self.assertRaises(ReplayError):
                geo.check_restart("uncertain_no_repeat", [interrupted, resumed])

    def test_unrelated_preflight_error_does_not_count_as_corruption(self):
        fatal = {"events": [{"event": "fatal_error", "error": "unrelated"}]}
        for scenario in ("corrupt_journal", "torn_journal"):
            with self.assertRaises(ReplayError):
                geo.check_restart(scenario, [fatal])


if __name__ == "__main__":
    unittest.main()
