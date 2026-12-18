"""Validate PlainProof geometry and independently verify the original synthetic job."""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from check_pearl_proofs import inspect_proof
from replay_pool import (
    MAX_ENCODED_PROOF,
    MAX_RAW_PROOF,
    ROOT,
    ReplayError,
    decode_proof,
    require,
    require_official_acceptance,
    run_command,
    sha256,
    strict_object,
)
from verify_panel_receipts import CHECKER_SHA256, solution_for_layout

SCHEMA = "neuro.geo1_proof_shape.v1"
GEO1 = (1536, 6016)
BASELINE = (1536, 5120)


class ProofShapeError(ValueError):
    def __init__(self, message, observation=None):
        super().__init__(message)
        self.observation = observation


def checker_identity(reference: Path, build_report: Path) -> str:
    """Bind the checker to the project pin before launching any child."""
    config_raw = (ROOT / "configs/proof-build.json").read_bytes()
    config = strict_object(config_raw)
    build = strict_object(build_report.read_bytes(), limit=1024 * 1024)
    require(
        build.get("schema") == "neuro.proof_build.v2"
        and build.get("passed") is True
        and build.get("stub_used") is False
        and build.get("locks_unchanged") is True,
        "Expected a successful pinned, non-stub proof build",
    )
    require(
        build.get("config_sha256") == sha256(config_raw)
        and build.get("config") == config,
        "Official proof configuration changed",
    )
    artifacts = build.get("artifacts")
    checker = (
        artifacts.get("reference_checker") if isinstance(artifacts, dict) else None
    )
    require(
        isinstance(checker, dict)
        and checker.get("sha256") == CHECKER_SHA256
        and sha256(reference.read_bytes()) == CHECKER_SHA256,
        "Official checker differs from the project pin or build report",
    )
    return config["reference_commit"]


def official_verify(
    raw: bytes,
    header: str,
    cert_version: int,
    nbits: str,
    reference: Path,
    build_report: Path,
) -> dict:
    reference = reference.resolve(strict=True)
    commit = checker_identity(reference, build_report)
    with tempfile.TemporaryDirectory(prefix="geo1-proof-shape-") as directory:
        work = Path(directory)
        proof = work / "proof.b64"
        proof.write_bytes(base64.b64encode(raw))
        process = run_command(
            [
                str(reference),
                "--header-hex",
                header,
                "--proof-base64-file",
                str(proof),
                "--cert-version",
                str(cert_version),
                "--nbits",
                nbits,
            ],
            cwd=work,
            timeout_s=15,
            max_log_bytes=16384,
            stage="geo1-proof-shape-official",
        )
    result = strict_object(process["stdout"].encode(), limit=16384)
    require_official_acceptance(process, result, commit)
    require(
        result.get("verifier") == "official_pearl_verify_plain_proof"
        and result.get("proof_kind") == "PlainProof"
        and type(result.get("proof_bytes")) is int
        and result["proof_bytes"] == len(raw)
        and type(result.get("cert_version")) is int
        and result["cert_version"] == cert_version
        and result.get("nbits") == nbits,
        "Official verifier returned inconsistent evidence",
    )
    return result


def geometry_observation(
    raw: bytes,
    rows: int,
    cols: int,
    tile_row: int | None,
    tile_col: int | None,
    commitment_a: str | None,
    commitment_b: str | None,
) -> dict:
    """Return layout observations only. This function cannot attest verification."""
    require(
        type(raw) is bytes and 0 < len(raw) <= MAX_RAW_PROOF,
        "Missing or oversized PlainProof",
    )
    require(
        type(rows) is int and type(cols) is int and (rows, cols) in (GEO1, BASELINE),
        "Expected a supported GB202 comparison shape",
    )
    require(
        (tile_row is None and tile_col is None)
        or (
            type(tile_row) is int
            and type(tile_col) is int
            and 0 <= tile_row < rows
            and 0 <= tile_col < cols
            and tile_row % 8 == tile_col % 16 == 0
        ),
        "Tile row and column must describe one aligned in-bounds tile",
    )
    for root in (commitment_a, commitment_b):
        require(
            root is None or (type(root) is str and re.fullmatch(r"[a-f0-9]{64}", root)),
            "Invalid expected commitment",
        )
    # Check all length and index bounds before calling the fixture inspector.
    shape = (int.from_bytes(raw[:8], "little"), int.from_bytes(raw[8:16], "little"))
    require(shape in (GEO1, BASELINE), "Unexpected PlainProof geometry")
    (root_a, rows_a), (root_b, rows_b) = solution_for_layout(
        raw, (*shape, 4096, 128), (8, 16)
    )
    decoded = inspect_proof(raw)
    require(
        rows_a == tuple(decoded["a"]["row_indices"])
        and rows_b == tuple(decoded["bt"]["row_indices"])
        and root_a.hex() == decoded["a"]["root_hex"]
        and root_b.hex() == decoded["bt"]["root_hex"],
        "Proof layout and selected rows are inconsistent",
    )
    observation = {
        "observed_shape": [decoded["m"], decoded["n"]],
        "expected_shape": [rows, cols],
        "shape_matches": decoded["m"] == rows and decoded["n"] == cols,
        "observed_tile": {"row": rows_a[0], "col": rows_b[0]},
        "tile_valid": (
            rows_a == tuple(range(rows_a[0], rows_a[0] + 8))
            and rows_b == tuple(range(rows_b[0], rows_b[0] + 16))
            and rows_a[0] % 8 == 0
            and rows_b[0] % 16 == 0
            and rows_a[-1] < decoded["m"]
            and rows_b[-1] < decoded["n"]
        ),
        "commitment_a_matches": None
        if commitment_a is None
        else decoded["a"]["root_hex"] == commitment_a,
        "commitment_b_matches": None
        if commitment_b is None
        else decoded["bt"]["root_hex"] == commitment_b,
        "tile_matches": None,
    }
    if tile_row is not None:
        observation["expected_tile"] = {"row": tile_row, "col": tile_col}
        observation["tile_matches"] = rows_a[0] == tile_row and rows_b[0] == tile_col
    return observation


def shape_require(condition: bool, message: str) -> None:
    if not condition:
        raise ProofShapeError(message)


def require_valid_geometry(observation: dict) -> None:
    shape_require(
        observation["shape_matches"],
        f"Proof shape {observation['observed_shape']} differs from expected {observation['expected_shape']}",
    )
    shape_require(
        observation["tile_valid"],
        "Selected tile is outside or misaligned with the expected geometry",
    )
    shape_require(
        observation["tile_matches"] is not False,
        "Selected tile differs from the required tile",
    )
    shape_require(
        observation["commitment_a_matches"] is not False
        and observation["commitment_b_matches"] is not False,
        "Proof commitments differ from the expected job",
    )


def validate_proof(
    raw: bytes,
    rows: int,
    cols: int,
    header: str,
    cert_version: int,
    nbits: str,
    reference: Path,
    build_report: Path,
    tile_row: int | None = None,
    tile_col: int | None = None,
    commitment_a: str | None = None,
    commitment_b: str | None = None,
) -> dict:
    require(
        type(header) is str
        and re.fullmatch(r"[0-9a-fA-F]{152}", header)
        and type(cert_version) is int
        and cert_version == 3
        and type(nbits) is str
        and re.fullmatch(r"0x[0-9a-f]{8}", nbits),
        "Invalid v3 job",
    )
    observation = geometry_observation(
        raw, rows, cols, tile_row, tile_col, commitment_a, commitment_b
    )
    official = official_verify(
        raw, header, cert_version, nbits, reference, build_report
    )
    observation.update(
        official_verified=True,
        official_verifier=official,
        header_sha256=sha256(bytes.fromhex(header)),
        checker_sha256=CHECKER_SHA256,
    )
    try:
        require_valid_geometry(observation)
    except ProofShapeError as error:
        error.observation = observation
        raise
    return {
        "schema": SCHEMA,
        "passed": True,
        "proof_sha256": sha256(raw),
        "scope": "one_plainproof_not_tile_coverage_or_pool_acceptance",
        "observation": observation,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--proof", required=True, type=Path, help="base64 PlainProof file"
    )
    parser.add_argument("--rows", required=True, type=int)
    parser.add_argument("--cols", required=True, type=int)
    parser.add_argument("--header-hex", required=True)
    parser.add_argument("--cert-version", required=True, type=int)
    parser.add_argument("--nbits", required=True)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument(
        "--build-report", type=Path, default=ROOT / "artifacts/proof-build.json"
    )
    parser.add_argument("--tile-row", type=int)
    parser.add_argument("--tile-col", type=int)
    parser.add_argument("--commitment-a")
    parser.add_argument("--commitment-b")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.proof.open("rb") as stream:
            encoded = (
                stream.read(MAX_ENCODED_PROOF + 3)
                .removesuffix(b"\n")
                .removesuffix(b"\r")
            )
        raw, _ = decode_proof(encoded.decode("ascii"), gzip_negotiated=False)
        require(base64.b64encode(raw) == encoded, "Noncanonical input encoding")
        result = validate_proof(
            raw,
            args.rows,
            args.cols,
            args.header_hex,
            args.cert_version,
            args.nbits,
            args.reference,
            args.build_report,
            args.tile_row,
            args.tile_col,
            args.commitment_a,
            args.commitment_b,
        )
    except (OSError, ValueError, KeyError, ReplayError) as error:
        result = {"schema": SCHEMA, "passed": False, "error": str(error)}
        if isinstance(error, ProofShapeError) and error.observation is not None:
            result["observation"] = error.observation
    encoded_result = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        try:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(encoded_result)
        except OSError:
            print("Cannot create new output file", file=sys.stderr)
            return 1
    else:
        print(encoded_result, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
