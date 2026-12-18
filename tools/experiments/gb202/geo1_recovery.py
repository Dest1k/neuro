"""Fresh-process 1536x6016 recovery with independent proof geometry checks."""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from replay_pool import (
    ROOT,
    Job,
    ReplayError,
    backend_arguments,
    decode_proof,
    encode_message,
    inspect_proof,
    require,
    require_official_acceptance,
    run_command,
    sha256,
    stop_child,
    strict_object,
)
from replay_recovery import Phase, RecoveryPhase, check_outcomes, independent_case

GEO1 = (1536, 6016)
BASELINE = (1536, 5120)
ALTERNATE = (256, 256)
SMALL = (128, 128)
SCENARIOS = (
    "accepted_resume",
    "uncertain_no_repeat",
    "shape_change",
    "corrupt_journal",
    "torn_journal",
    "negative_128",
)
# Only the explicit CPU experiment target supports both compact widths.
DUAL_SCENARIOS = ("dual_shape_change", "dual_uncertain", "dual_wrong_shape")
GEO_ERROR = "GEO1 geometry mismatch:"
DEFAULT_ORACLE = ROOT / "build/geo1-recovery/geo1_recovery_oracle"


class GeoRecoveryError(ReplayError):
    pass


def geo_require(condition: bool, message: str) -> None:
    if not condition:
        raise GeoRecoveryError(f"{GEO_ERROR} {message}")


def expected_commitments(
    fixture: dict, index: int, rows: int, cols: int, oracle: Path | None = None
) -> dict[str, str]:
    """Recompute only signal roots; never repeat the expensive dense arithmetic."""
    require(
        (rows, cols) in (GEO1, BASELINE, ALTERNATE, SMALL),
        "Invalid independent geometry",
    )
    executable = (oracle or DEFAULT_ORACLE).resolve()
    process = run_command(
        [
            str(executable),
            "--index",
            str(index),
            "--rows",
            str(rows),
            "--cols",
            str(cols),
            "--header-hex",
            fixture["header_hex"],
        ],
        cwd=ROOT,
        timeout_s=10,
        max_log_bytes=4096,
        stage="geo1-independent-root",
    )
    require(
        process.get("returncode") == 0
        and not process.get("timed_out")
        and not process.get("launch_error")
        and process.get("output_complete") is True,
        "Independent root oracle failed",
    )
    report = strict_object(process["stdout"].encode(), limit=4096)
    require(
        report.get("attempt_index") == index
        and report.get("rows") == rows
        and report.get("cols") == cols,
        "Independent root oracle returned the wrong identity",
    )
    return {
        "commitment_a": report["commitment_a"],
        "commitment_b": report["commitment_b"],
    }


def valid_side(side: dict, width: int, dimension: int) -> bool:
    rows = side["row_indices"]
    if len(rows) != width:
        return False
    start = rows[0]
    return (
        0 <= start <= dimension - width
        and start % width == 0
        and rows == list(range(start, start + width))
        and side["total_leaves"] == dimension * 4
        and side["leaf_indices"] == list(range(4 * start, 4 * (start + width)))
    )


def geometry_observation(
    decoded: dict,
    fixture: dict,
    attempt_index: int,
    expected_shape: tuple[int, int],
    official_verified: bool,
    oracle: Path | None = None,
) -> dict:
    rows, cols = decoded.get("m"), decoded.get("n")
    require(
        type(rows) is int and type(cols) is int and rows > 0 and cols > 0,
        "Proof omitted its dimensions",
    )
    roots = expected_commitments(fixture, attempt_index, rows, cols, oracle)
    a_rows, bt_rows = decoded["a"]["row_indices"], decoded["bt"]["row_indices"]
    require(a_rows and bt_rows, "Proof omitted tile coordinates")
    tile_valid = valid_side(decoded["a"], 8, rows) and valid_side(
        decoded["bt"], 16, cols
    )
    return {
        "observed_shape": [rows, cols],
        "expected_shape": list(expected_shape),
        "shape_matches": [rows, cols] == list(expected_shape),
        "commitments_match": (
            decoded["a"]["root_hex"] == roots["commitment_a"]
            and decoded["bt"]["root_hex"] == roots["commitment_b"]
        ),
        "tile_valid": tile_valid,
        "observed_tile": {"row": a_rows[0], "col": bt_rows[0]},
        "expected_commitment_a": roots["commitment_a"],
        "expected_commitment_b": roots["commitment_b"],
        "official_verified": official_verified,
    }


def require_valid_geometry(observation: dict) -> None:
    geo_require(
        observation["official_verified"], "pinned verifier did not accept the proof"
    )
    geo_require(
        observation["shape_matches"],
        f"observed {observation['observed_shape']}, expected {observation['expected_shape']}",
    )
    geo_require(
        observation["commitments_match"],
        "signal commitments differ from the independent attempt",
    )
    geo_require(
        observation["tile_valid"],
        "observed tile is outside or misaligned with the proof geometry",
    )


class GeoRecoveryPhase(RecoveryPhase):
    def __init__(
        self,
        *args,
        shape: tuple[int, int],
        expected_shape: tuple[int, int] | None = None,
        oracle: Path | None = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        require(shape in (GEO1, BASELINE, ALTERNATE, SMALL), "Invalid recovery panel")
        self.panel_shape = shape
        self.expected_shape = expected_shape or shape
        self.oracle = oracle or DEFAULT_ORACLE
        self.geometry_observations = []

    def handle_submit(self, context, message: dict) -> None:
        request_id, issued, encoded = self.ledger.submission(context, message)
        ordinal = len(self.proofs)
        require(
            ordinal < len(self.phase.wire_attempts),
            "Unexpected extra/repeated wire submission after recovery",
        )
        expected_index = self.phase.wire_attempts[ordinal]
        fixture, _ = independent_case(self.attempt_fixtures, issued.job, expected_index)
        raw, wire = decode_proof(encoded, gzip_negotiated=context.gzip)
        decoded = inspect_proof(raw)
        proof_file = self.work / f"wire-{ordinal}-attempt-{expected_index}.b64"
        proof_file.write_bytes(base64.b64encode(raw))
        process = run_command(
            [
                str(self.reference),
                "--header-hex",
                issued.job.header_hex,
                "--proof-base64-file",
                str(proof_file),
                "--cert-version",
                str(issued.job.cert_version),
                "--nbits",
                issued.job.nbits,
            ],
            cwd=ROOT,
            timeout_s=15,
            max_log_bytes=16384,
            stage="geo1-official-verification",
        )
        verified = strict_object(process["stdout"].encode(), limit=16384)
        require_official_acceptance(process, verified, self.commit)
        observation = geometry_observation(
            decoded, fixture, expected_index, self.expected_shape, True, self.oracle
        )
        observation["official_verifier"] = verified
        self.geometry_observations.append(observation)
        require_valid_geometry(observation)
        record = {
            "id": request_id,
            "job_id": issued.job.job_id,
            "header_sha256": sha256(bytes.fromhex(issued.job.header_hex)),
            "target_be_hex": issued.job.target_hex,
            "expected_attempt_index": expected_index,
            "attempt_identity_independently_checked": True,
            "geometry_independently_checked": True,
            "proof_shape": observation["observed_shape"],
            "observed_tile": observation["observed_tile"],
            "proof_signal_commitment_a": decoded["a"]["root_hex"],
            "proof_signal_commitment_b": decoded["bt"]["root_hex"],
            "proof_sha256": sha256(raw),
            "wire_sha256": sha256(wire),
            "raw_bytes": len(raw),
            "wire_bytes": len(wire),
            "gzip": context.gzip,
            "official_verifier": verified,
            "synthetic_peer_accepted": None,
        }
        self.proofs.append(record)
        if self.phase.acknowledgement == "kill_after_receive":
            self.killed_after_receive = True
            stop_child(self.process)
            self.close(context)
            return
        accepted = self.phase.acknowledgement == "accept"
        require(
            accepted or self.phase.acknowledgement == "reject",
            "Invalid acknowledgement plan",
        )
        record["synthetic_peer_accepted"] = accepted
        reply = {"jsonrpc": "2.0", "id": request_id, "result": accepted}
        if not accepted:
            reply["error"] = {
                "code": 23,
                "message": "synthetic recovery test rejection",
            }
        self.send(context, encode_message(reply))


@dataclass(frozen=True)
class PlannedPhase:
    phase: Phase
    shape: tuple[int, int]
    expected_shape: tuple[int, int] | None = None


def scenario_plan(name: str, job: Job) -> list[PlannedPhase]:
    if name == "accepted_resume":
        return [
            PlannedPhase(Phase("first", job, (0,), (0,), {"accepted": 1}), GEO1),
            PlannedPhase(Phase("resume", job, (1,), (1,), {"accepted": 2}), GEO1),
        ]
    if name == "uncertain_no_repeat":
        return [
            PlannedPhase(
                Phase("first", job, (0,), (0,), acknowledgement="kill_after_receive"),
                GEO1,
            ),
            PlannedPhase(
                Phase("resume", job, (1,), (1,), {"uncertain": 1, "accepted": 1}), GEO1
            ),
        ]
    if name == "shape_change":
        return [
            PlannedPhase(Phase("first", job, (0,), (0,), {"accepted": 1}), GEO1),
            PlannedPhase(Phase("changed", job, (0,), (0,), {"accepted": 2}), ALTERNATE),
            PlannedPhase(Phase("return", job, (1,), (1,), {"accepted": 3}), GEO1),
        ]
    if name in ("dual_shape_change", "dual_uncertain"):
        lost = name == "dual_uncertain"
        first, other = (GEO1, BASELINE) if lost else (BASELINE, GEO1)
        plan = []
        for i, (stage, shape) in enumerate(
            zip(
                ("first", "changed", "return", "return_other"),
                (first, other, first, other),
                strict=True,
            )
        ):
            attempts = (i // 2,)
            if lost and i == 0:
                phase = Phase(
                    stage, job, attempts, attempts, acknowledgement="kill_after_receive"
                )
            else:
                outcomes = (
                    {"accepted": i, "uncertain": 1} if lost else {"accepted": i + 1}
                )
                phase = Phase(stage, job, attempts, attempts, outcomes)
            plan.append(PlannedPhase(phase, shape))
        return plan
    if name == "dual_wrong_shape":
        # A genuine 6016 proof must not satisfy a 5120 expectation, even
        # when both workloads use the same header, rows and attempt index.
        return [PlannedPhase(Phase("negative", job, (0,), (0,)), GEO1, BASELINE)]
    if name in ("corrupt_journal", "torn_journal"):
        return [
            PlannedPhase(Phase("first", job, (0,), (0,), {"accepted": 1}), GEO1),
            PlannedPhase(Phase("damaged", job, (), (), preflight_error=True), GEO1),
        ]
    if name == "negative_128":
        return [
            PlannedPhase(
                Phase("negative", job, (0,), (0,), {"accepted": 1}), SMALL, GEO1
            )
        ]
    raise ReplayError("Unknown GEO1 recovery scenario")


def load_inputs(native: Path, reference: Path) -> tuple[dict, dict, dict, str]:
    config_path = ROOT / "configs/proof-build.json"
    config = json.loads(config_path.read_text())
    build = json.loads((ROOT / "artifacts/proof-build.json").read_text())
    require(
        build.get("passed") is True
        and sha256(reference.read_bytes())
        == build["artifacts"]["reference_checker"]["sha256"]
        and build.get("config_sha256") == sha256(config_path.read_bytes()),
        "Official checker/configuration does not match the successful pinned proof build",
    )
    proof_path = ROOT / "native/fixtures/proof_manifest.json"
    proof_fixtures = json.loads(proof_path.read_text())
    fixture = next(
        item for item in proof_fixtures["cases"] if item["name"] == "v3_zero_b"
    )
    attempt_path = ROOT / "native/fixtures/attempt_manifest.json"
    attempt_fixtures = json.loads(attempt_path.read_text())
    require(
        attempt_fixtures.get("schema") == "neuro.attempt_fixtures.v1"
        and attempt_fixtures.get("root_seed_hex") == fixture["seed_hex"]
        and attempt_fixtures.get("historical_attempt0_exact") is True,
        "Unexpected independent attempt fixture manifest",
    )
    require(
        all(
            sha256((ROOT / name).read_bytes()) == digest
            for name, digest in attempt_fixtures["sources_sha256"].items()
        )
        and sha256((ROOT / "native/fixtures/attempt_golden.hpp").read_bytes())
        == attempt_fixtures["header_sha256"],
        "Independent attempt fixture sources changed",
    )
    require(
        native.is_file() and os.access(native, os.X_OK),
        "Native replay client is not executable",
    )
    return config, fixture, attempt_fixtures, config["reference_commit"]


def check_negative(
    phase: dict, observations: list[dict], expected=GEO1, actual=SMALL
) -> None:
    """Only the intended shape mismatch is a valid negative control."""
    require(
        phase.get("passed") is False
        and "cleanup_error" not in phase
        and phase.get("error")
        == f"{GEO_ERROR} observed {list(actual)}, expected {list(expected)}"
        and len(observations) == 1,
        "Missing or unexpected rejection of the wrong-shape control",
    )
    item = observations[0]
    require(
        item["observed_shape"] == list(actual)
        and item["expected_shape"] == list(expected)
        and item["shape_matches"] is False
        and item["official_verified"] is True
        and item["commitments_match"] is True
        and item["tile_valid"] is True,
        "The wrong-shape control must be valid apart from its shape",
    )


def check_dual(name: str, phases: list[dict]) -> None:
    """Cross-check both widths against one another, including the peer's lost ACK."""
    lost = name == "dual_uncertain"
    shapes = (GEO1, BASELINE) if lost else (BASELINE, GEO1)
    roots_a, roots_b, last_connection = {}, {}, {}
    proof_ids, jobs = set(), set()
    require(len(phases) == 4, "Both compact panels must resume")
    for i, phase in enumerate(phases):
        index, slot = divmod(i, 2)
        bound = [e for e in phase["events"] if e["event"] == "journal_bound"]
        require(len(bound) == 1, "Missing or duplicate work binding")
        binding = bound[0]
        for field, value in (
            ("work_id", slot + 1),
            ("connection", i + 1),
            ("next_attempt", index),
        ):
            require(
                type(binding[field]) is int and binding[field] == value,
                "Incorrect dual binding",
            )
        require(binding["resumed"] is bool(index), "Incorrect resume flag")
        last_connection[slot + 1] = i + 1
        require(len(phase["submitted_proofs"]) == 1, "Expected exactly one wire proof")
        proof = phase["submitted_proofs"][0]
        jobs.add((proof["job_id"], proof["header_sha256"], proof["target_be_hex"]))
        proof_ids.add(proof["proof_sha256"])
        require(
            proof["proof_shape"] == list(shapes[slot])
            and type(proof["expected_attempt_index"]) is int
            and proof["expected_attempt_index"] == index,
            "Unexpected panel or attempt",
        )
        # A depends on the attempt with fixed rows. Zero B depends on the width.
        a, b = proof["proof_signal_commitment_a"], proof["proof_signal_commitment_b"]
        require(
            roots_a.setdefault(index, a) == a and roots_b.setdefault(slot, b) == b,
            "Inconsistent signal roots across restarts",
        )
        if lost and i == 0:
            require(
                proof["synthetic_peer_accepted"] is None
                and "native_report" not in phase,
                "Unexpected ACK or report for interrupted process",
            )
            continue
        require(
            proof["synthetic_peer_accepted"] is True, "Missing peer acknowledgement"
        )
        report = phase["native_report"]
        check_outcomes(report, {"accepted": i + 1 - int(lost), "uncertain": int(lost)})
        journal = report["journal"]
        require(
            journal["poisoned"] is False
            and type(journal["attempts_consumed"]) is int
            and type(journal["connections"]) is int
            and journal["connections"] == i + 1
            and all(type(w["last_connection"]) is int for w in journal["works"])
            and {w["work_id"]: w["last_connection"] for w in journal["works"]}
            == last_connection,
            "Durable connection history differs from the issued sequence",
        )
    require(len(jobs) == 1 and len(proof_ids) == 4, "Job changed or proof repeated")
    require(
        len(set(roots_a.values())) == len(set(roots_b.values())) == 2,
        "Distinct attempts or panel widths collapsed",
    )


def check_restart(name: str, phases: list[dict]) -> None:
    """Check all durable positions, including work inactive during a shape change."""
    if name in ("corrupt_journal", "torn_journal"):
        reason = (
            "journal checksum mismatch"
            if name == "corrupt_journal"
            else "truncated journal frame"
        )
        errors = [
            event["error"]
            for event in phases[-1]["events"]
            if event["event"] == "fatal_error"
        ]
        require(errors == ["search journal: " + reason], "Wrong journal failure")
        return
    if name in ("negative_128", "dual_wrong_shape"):
        return
    ids = []
    for phase in phases:
        bound = [
            event["work_id"]
            for event in phase["events"]
            if event["event"] == "journal_bound"
        ]
        require(
            len(bound) == 1 and type(bound[0]) is int and bound[0] > 0,
            "Invalid work binding",
        )
        ids.append(bound[0])
    if name in ("dual_shape_change", "dual_uncertain"):
        check_dual(name, phases)
        expected = [{1: 1}, {1: 1, 2: 1}, {1: 2, 2: 1}, {1: 2, 2: 2}]
    elif name == "shape_change":
        require(
            len(ids) == 3 and ids[0] != ids[1] and ids[2] == ids[0],
            "Shape switch did not restore the original work identity",
        )
        expected = [{ids[0]: 1}, {ids[0]: 1, ids[1]: 1}, {ids[0]: 2, ids[1]: 1}]
    else:
        require(len(ids) == 2 and ids[0] == ids[1], "Restart changed work identity")
        expected = [{ids[0]: 1}, {ids[0]: 2}]
    for phase, positions in zip(phases, expected, strict=True):
        if name in ("uncertain_no_repeat", "dual_uncertain") and phase is phases[0]:
            continue  # intentionally killed before a completion report
        works = phase["native_report"]["journal"]["works"]
        require(
            len(works) == len(positions)
            and all(
                type(w["work_id"]) is int and type(w["next_attempt"]) is int
                for w in works
            )
            and {w["work_id"]: w["next_attempt"] for w in works} == positions,
            "Unexpected durable attempt positions",
        )


def replay(args) -> dict:
    backend_arguments("cpu", None)
    native, reference = args.native.resolve(), args.reference.resolve()
    oracle = args.oracle.resolve()
    require(
        oracle.is_file() and os.access(oracle, os.X_OK),
        "Independent root oracle is not executable",
    )
    _config, fixture, attempt_fixtures, commit = load_inputs(native, reference)
    job = Job("geo1-recovery-same-id", fixture["header_hex"])
    for index in (0, 1):
        golden, _ = independent_case(attempt_fixtures, job, index)
        require(
            expected_commitments(golden, index, *SMALL, oracle)
            == {
                key: golden["digests"][key] for key in ("commitment_a", "commitment_b")
            },
            "Independent oracle differs from the original 128 gold",
        )
    args.work_dir.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=args.work_dir.resolve()))
    results = []
    for name in SCENARIOS + DUAL_SCENARIOS:
        if name not in (args.scenario or SCENARIOS):
            continue
        work = run_dir / name
        work.mkdir()
        journal = work / "search.journal"
        result = {
            "name": name,
            "passed": True,
            "phases": [],
            "geometry_observations": [],
        }
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        damaged = None
        try:
            listener.bind(("127.0.0.1", 0))
            listener.listen(2)
            listener.setblocking(False)
            for number, planned in enumerate(scenario_plan(name, job)):
                phase = planned.phase
                if phase.preflight_error:
                    raw = bytearray(journal.read_bytes())
                    require(
                        len(raw) > 32,
                        "Valid journal is too short for a corruption fixture",
                    )
                    if name == "corrupt_journal":
                        raw[len(raw) // 2] ^= 0x40
                    else:
                        del raw[-7:]
                    damaged = bytes(raw)
                    journal.write_bytes(damaged)
                runner = GeoRecoveryPhase(
                    phase,
                    journal=journal,
                    native=native,
                    reference=reference,
                    commit=commit,
                    fixture=fixture,
                    work=work / f"{number}-{phase.name}",
                    deadline_ms=args.deadline_ms,
                    backend="cpu",
                    device=None,
                    attempt_fixtures=attempt_fixtures,
                    shape=planned.shape,
                    expected_shape=planned.expected_shape,
                    oracle=oracle,
                )
                observed = runner.run_on_listener(listener)
                result["geometry_observations"].extend(runner.geometry_observations)
                result["phases"].append(observed)
                if planned.expected_shape is not None:
                    check_negative(
                        observed,
                        runner.geometry_observations,
                        planned.expected_shape,
                        planned.shape,
                    )
                    observed["expected_rejection"] = True
                    continue
                if damaged is not None:
                    require(
                        journal.read_bytes() == damaged,
                        "A damaged journal was changed/reset by refused recovery",
                    )
                if not observed["passed"]:
                    result["passed"] = False
                    break
            if result["passed"]:
                check_restart(name, result["phases"])
        except (OSError, ValueError, KeyError, ReplayError) as error:
            result.update(passed=False, error=str(error))
        finally:
            listener.close()
        results.append(result)
        print(
            json.dumps(
                {
                    "scenario": name,
                    "passed": result["passed"],
                    "phases": len(result["phases"]),
                    "error": result.get("error"),
                }
            ),
            flush=True,
        )
    phases = [phase for result in results for phase in result["phases"]]
    observations = [
        observation
        for result in results
        for observation in result["geometry_observations"]
    ]
    return {
        "schema": "neuro.geo1_recovery.v1",
        "passed": bool(results) and all(result["passed"] for result in results),
        "transport": "isolated_loopback_fresh_processes",
        "backend": "cpu",
        "expected_shape": None
        if any(r["name"] in DUAL_SCENARIOS for r in results)
        else list(GEO1),
        "scenarios_run": len(results),
        "process_phases_run": len(phases),
        "scenarios": results,
        "official_proofs_checked": len(observations),
        "geometry_accepted_proofs": sum(
            observation["official_verified"]
            and observation["shape_matches"]
            and observation["commitments_match"]
            and observation["tile_valid"]
            for observation in observations
        ),
        "official_reference_commit": commit,
        "binaries": {
            "native_sha256": sha256(native.read_bytes()),
            "official_sha256": sha256(reference.read_bytes()),
            "oracle_sha256": sha256(oracle.read_bytes()),
        },
        "work_dir": str(run_dir),
        "external_pool_connection": False,
        "live_pool_acceptance": False,
        "gpu_execution": False,
        "power_loss_tested": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--oracle", type=Path, default=DEFAULT_ORACLE)
    parser.add_argument(
        "--work-dir", type=Path, default=ROOT / "artifacts/geo1-recovery"
    )
    parser.add_argument(
        "--output", type=Path, default=ROOT / "artifacts/geo1-recovery.json"
    )
    parser.add_argument(
        "--scenario", action="append", choices=SCENARIOS + DUAL_SCENARIOS
    )
    parser.add_argument("--deadline-ms", type=int, default=15000)
    args = parser.parse_args()
    try:
        require(
            1000 <= args.deadline_ms <= 30000,
            "Native deadline must be between 1000 and 30000 ms",
        )
        report = replay(args)
    except (OSError, ValueError, KeyError, StopIteration, ReplayError) as error:
        report = {
            "schema": "neuro.geo1_recovery.v1",
            "passed": False,
            "error": str(error),
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {
                key: report.get(key)
                for key in (
                    "schema",
                    "passed",
                    "scenarios_run",
                    "process_phases_run",
                    "official_proofs_checked",
                    "geometry_accepted_proofs",
                    "error",
                )
            }
        )
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
