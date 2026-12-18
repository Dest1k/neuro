"""Offline PlainProof geometry tests with the pinned official verifier."""

import base64
import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/experiments/gb202"))
import geo1_proof_shape as shape
from replay_pool import ReplayError

ROOT = Path(__file__).resolve().parents[1]
# gzip of synthetic raw PlainProof. LAST_PROOF is the published GEO1 corner fixture.
GEO1_PROOF = (
    "H4sIAAAAAAACA+3VW0yTZxzH8QqiFQV6ALQCbT0gIjiGiCDSUpXpYpY4ppLGTNzWopkJNCwaZZgAEUJgm1Bnq0Zx"
    "uiXMUaIxEo02S6Ydm5w8JstQEc10s252BwmIHWbJ9vdiXO9iid/PzS/PTdPmed9vFRMUf6ua+s8qVHKWo1FWMV4B"
    "4EVHBwDQAQB0AAAdAEAHANABAHQAAB0AQAcA0AEAdAAAHQBABwDQAQB0AAAdAEAHANABAHQAAB0AQAcA0AEAdAAA"
    "HQBABwDQAQB0AAAdAEAHANABAHQAeOEZx5zHyYbIho7JRZjsBNmJskrZSbLhspNlp8hGyEbKRsmqZNWyGlmtbLRs"
    "jGys7FTZabI62emycbLxsgmyelmD4t8fMNrlfZZ+an7bUFOjx1Pbdu+rvj8f7U2NcBwZzXilem7SnOe/03Tqxzhv"
    "av76meEB98+3stxfvpnuj63RDt7atv2HrdbhvOs5duvQ0aKD6dYnibtym5LrqsrOdC03PHJdXtH+0F6xzm8+oD57"
    "vilzvce7M03jDhm/NLz2mNF2bsFtS+u9gZbsbkt1Y9h+5UhwX0RPlFLXG+3e6Lzf4EzRXbFftK05vWFwWeljra8w"
    "wVsV2R5fGrxT5jzZHzDp6w+fcG1WWfsM25prkgKa4mJt/aWY2AtJeb69lQpHY36lw7OnZaTArwzefW3V8C9DgR1L"
    "mmtv//Rb+bzR3R3mRGty4WqjdXV53I4jrnLbLLujTn/NPqD+Xnt6Uqj/g8Y05/uv3yy43pz5tEX5Hz03Fv6PANAB"
    "AHQAAB0AQAcA0AEAdAAAHQBABwDQAQB0AAAdAEAHANABAHQAAB0AQAcA0AEAdAAAHQBABwDQAQB0AAAdAEAHANAB"
    "AHQAAB0AQAcA0AEAdAAAHQBABwDQAQB0AAAdAEAHANABAHQAAB0AQAcA0AEAdAAAHQBABwDQAQB0AAAdAEAHANAB"
    "AHQAAB0AQAcA0AEAdAAAHQBABwDQAQB0AAAdAEAHANABAHQAAB0AICxjzuNkQ2RDx+QiTHaC7ERZpewk2XDZybJT"
    "ZCNkI2WjZFWyalmNrFY2WjZGNlZ2quw0WZ3sdNk42XjZBFm9rEHWKDtDdqbsLNnZsomyc2STZOfKJsvOk02RTZWd"
    "L/uSbJrsy7LpsgtkM2QXymbKLpLNks2WXSybI7tENlfWJGuWzXt+8UXy/d5OybYVPG19teaQa3t++6GVn/7a0HHS"
    "mqj3Je//brTzw+f3ez3Hbh06WnQw3fokcVduU3JdVdmZruWGR67LK9of2ivW+c0H1GfPN2Wu93h3pmncIeOXhtce"
    "M9rOLbhtab030JLdbaluDNuvHAnui+iJUup6o90bnfcbnCm6K/aLtjWnNwwuK32s9RUmeKsi2+NLg3fKnCf7AyZ9"
    "/eETrs0qa59hW3NNUkBTXKytvxQTeyEpz7e3UuFozK90ePa0jBT4lUM3/miONM42f3Q85r0tV/vM6l2DJf2LOxav"
    "+fytMyPv3uz1rRhe21N4t9OsHiy5scfSfbzi2eTgrc8OlpRsMvmKvsm5a3+Qe6504ag1R3FgyzXVJmXC2sMN2e98"
    "/In6fFvWqm+Dw/pFD/p3m0JW3qjNKP2i82rwzu+hX/dZ6vJn2LZq31jWqvqfvFd/AQ/LiFuQiQEA"
)
BASELINE_PROOF = (
    "H4sIAAAAAAACA+3VW1BUdQDH8c1biwYCCxQqsHlDRGO0HBUBycgaphk1jdmxVEYWLQt2NDXNZoAADbzAIld1ES+B"
    "uaQZhApeUvISipn2EN6Z1FoTppIwIrQHfz7kc29+Py/fOTNnzsw585/fMfQyPOCjej5Iqi7NqqGHAcDjjh0AwA4A"
    "YAcAsAMA2AEA7AAAdgAAOwCAHQDADgBgBwCwAwDYAQDsAAB2AAA7AIAdAMAOAGAHALADANgBAOwAAHYAADsAgB0A"
    "wA4AYAcAsAMA2AEA7AAAdgB47JkfuX5C7aZ2f2Queqq91CdVo+qm9lb7qE+p7qqH2lf1VL1Ub9Wk+qi+qp/6tPqM"
    "6q/2U/urA9QANVANMvz3AV0NdfdGVY2sbM/NcTozK69/3fRPS/4Id1tZ1/Mvpw0LHvrwPSOrbvavGxEzc2Dv1sJf"
    "L40tPPjWKJdfhqnt0pIPflpsuTvxfLjV0r5l9sZRlr+GpEfkhqxKXbi34aWgloLvJlffsq54wxVV4rX/SO6Ymc66"
    "j8K8C7v1eLF35g5zQu3oK9E7r18tH3cqOi2nZ7Gxo7PI/XRfo3+jT+Ec+41se6j/WevJhOk1s9omJd8x1ccF1KV6"
    "VA9I7ry20L7ncmtkYFbp7oL5npamoCWOjOBW78REU9YZX7+jwRPr81MMtpyYFJszr7xjmsvY2fxa7N3b7a3LJjgy"
    "r/z82/LhXeuORQ2xhMRNMVumLO+/rKxgecIgq21V4DnrVa8fTTVu3V2rc8LsH069OO28Y8zf5cb/6dxE8z8CwA4A"
    "YAcAsAMA2AEA7AAAdgAAOwCAHQDADgBgBwCwAwDYAQDsAAB2AAA7AIAdAMAOAGAHALADANgBAOwAAHYAADsAgB0A"
    "wA4AYAcAsAMA2AEA7AAAdgAAOwCAHQDADgBgBwCwAwDYAQDsAAB2AAA7AIAdAMAOAGAHALADANgBAOwAAHYAADsA"
    "gB0AwA4AYAcAsAMA2AEA7AAAdgAAOwCAHQDADgBgBwCwAwDYAQDsAAB2AAA7AECi1VQ1Tf1YTVcz1Ex1pbpK/UTN"
    "UrPV1eoada26Ts1Rc1W7mqeuV/PVArVQLVKL1RJ1g7pR3aQ61FJ1s1qmblG3qtvU7eqnarlaoe5QP1N3qk61Uv1c"
    "3aXuVr9Q96hfqlVqtfqVWqPuVfep+9VatU49oB5UD6mHHx6EqQ8Stdh9zYn7zvQ7mxLORbjCU/PssSWvf3Nzu/v8"
    "CccPxr8X76bb3w2bd9iZWn4t+9UdU09OGBMxLLchpGrzZFdQ3Djb/ax9W2+1xVUPf/tPY0V7ZLy5oeJAS/ai4vU/"
    "1C6N3XDxzVfmdsWcik7L6Vls7Ogscj/d1+jf6FM4x34j2x7qf9Z6MmF6zay2Scl3TPVxAXWpHtUDkjuvLbTvudwa"
    "GZhVurtgvqelKWiJIyO41Tsx0ZR1xtfvaPDE+vwUgy0nJsXmzCvvmOYytl/4w+FhHhy1dpfvogXfN0V5pbclXR5/"
    "bPz0ivi9He9cbKyffHfG6bjmb6O82pIu5EWf2rXiXp/OS9s2JiXNi6yffTy82fpLRG3yC12WcEPJgnOe84wBM0qz"
    "x81dv9nrSOXY2BOdTekBK/rdLjvk9A99P6C5qLri8PmdIb/nRp5xa1l6Y+Voh6e+k1l9Vh2oDlIHq0PUoWqwOkwN"
    "UYeroeoIdaT6nBqm/gsOaP5ekIkBAA=="
)
LAST_PROOF = (
    "H4sIAAAAAAAC/+3V+0/VZQDH8SNekMjN1RQ0QXCZF7I13UgNJlMcpuBSgawpg4J5JGui6DGR6GJlXkptUkskQhag"
    "ZihqRCmkR64Jxk09QCECgsBBOCgIAm3x+S98v35579meX57vD5+vYYzhfx85DdcwXmcd3VTDKAOAJx07AIAdAMAO"
    "AGAHALADANgBAOwAAHYAADsAgB0AwA4AYAcAsAMA2AEA7AAAdgAAOwCAHQDADgBgBwCwAwDYAQDsAAB2AAA7AIAd"
    "AMAOAGAHALADANgBAOwA8MRzU+uchntbrVfvqA1qo9qk3lWb1Rb1ntqqtqntqlXtUO+rnWqXalO71QfqQ7VH7VUf"
    "qX1qv/pYHVAH1SHV4Dyc6nfdxsT5/WJqrAvf53+gO9R6PzRwiqm6oPtowjfrS/332ut6Rrb5YnnOvk+yjCdDnCZk"
    "eq0M9rK8FFg2+ktX89cz3dOqJg8am9Lfs84921TYkh9a5LC8JKjLOTl2KKZx589z57Wv2jhlxTOnPK/vMZqeTTmU"
    "75FXM7staeyOyLT9AUXe34/8bF/53vmnjL6ub20PGpdbO3ltkN2u0wk+07/KnJFT0LHBM2p8evSx+RfXxvW/X+Nv"
    "s4tsCz+8aEPuIv+zZ4oSZ/pczrZLOeL4w4+Hz/uM66kwH7UUBxncl7zZu8ZjY0S65bnDaWEBm0eMKc2rtE70uLRl"
    "Tfbm1kMLbTe2LX01IGndsWVz3B2yUqPG6p29o/Vd1T61X32sDqiD6pDqw/8GADsAgB0AwA4AYAcAsAMA2AEA7AAA"
    "dgAAOwCAHQDADgBgBwCwAwDYAQDsAAB2AAA7AIAdAMAOAGAHALADANgBAOwAAHYAADsAgB0AwA4AYAcAsAMA2AEA"
    "7AAAdgAAOwCAHQDADgBgBwCwAwDYAQDsAAB2AAA7AIAdAMAOAGAHALADANgBAOwAAHYAADsAgB0AwA4AYAcAsAMA"
    "2AEA7AAAdgAAOwCAHQDADgBgBwCwAwDYAQDsAADxUXPXD/dP9bJ6RTWrV9U8NV8tUAvVIrVY/Uu9ppaopep19W+1"
    "TC1XK9RKtUq9od5Ub6kWtVqtUWvVf9R/1Tr1tlqv3lEb1Ea1Sb2rNqst6j21VW1T21Wr2qHeVzvVLtWmdqsP1Idq"
    "j9qrPlL71H71sTqgDqpDqiFkOHPCPOa/s6rvxLLdCUdMvucS/JI79l49s3a665VZ31UNFO631/XiXfOyHY/kOh54"
    "arn1jV9nnPdfuHjqH4HFS9NzHXtSkhMdvV+pCs+J2TPJc+rHq+1em7bYddTlpwPLXBbkJxzftOhmrDHYuyNrWo2t"
    "xXbVb3lzRMjqF7wjM4osvheyEzO2mFbWmV+PXZLoe9G5LN5mMQ2O9jZP+CluQcXzoS6nU27ZX+u6+9v03N0NbiF9"
    "tQlh11NC4nreDq+M78ypH7HJPeOL48aD8b/f+tQlZnJb0qWTkzy2utz+9lxqTvmJWZ0HvUsc2rc3fj73mPGCS2XF"
    "NPO6F/1ORpSmelUHR0TPjjoVPntipqNppPu9l8frnZudhhulblG3qtHqNnW7alJ3qB+oO9UYdZcaq36oxqn/Ac1d"
    "Xy0wiQEA"
)
CHECKER = Path(
    os.environ.get(
        "NEURO_GB202_REFERENCE",
        ROOT / "build/proof-target/x86_64-unknown-linux-gnu/release/pearl-proof-check",
    )
)
BUILD = Path(
    os.environ.get("NEURO_PROOF_BUILD_REPORT", ROOT / "artifacts/proof-build.json")
)
MANIFEST = json.loads((ROOT / "native/fixtures/proof_manifest.json").read_bytes())
HEADER = next(c["header_hex"] for c in MANIFEST["cases"] if c["name"] == "v3_zero_b")
TARGET = MANIFEST["pool_target_nbits"]
CORNER_TARGET = "0x1e1fffff"


def proof_bytes(encoded):
    return gzip.decompress(base64.b64decode(encoded, validate=True))


def validate(encoded=GEO1_PROOF, geometry=shape.GEO1, **change):
    fields = {
        "header": HEADER,
        "cert_version": 3,
        "nbits": TARGET,
        "reference": CHECKER,
        "build_report": BUILD,
    }
    return shape.validate_proof(proof_bytes(encoded), *geometry, **(fields | change))


class LayoutTests(unittest.TestCase):
    def test_exact_fixtures_without_claiming_official_verification(self):
        for encoded, geometry, row, col, digest in (
            (
                GEO1_PROOF,
                shape.GEO1,
                0,
                0,
                "44814a2d5d62e6d009472370e3a04ce3d2b84207d4d9d6d561dca2f65fbc9abb",
            ),
            (
                BASELINE_PROOF,
                shape.BASELINE,
                0,
                32,
                "16ce8ff51abfa23b16e7515e3915718d8b3da5d26b82dd1ea1400ac064ab5568",
            ),
            (
                LAST_PROOF,
                shape.GEO1,
                1528,
                6000,
                "29e7ac4b250828c4e3a0065e08724196e2135d0f6da73f64083e9ffedc12be2d",
            ),
        ):
            raw = proof_bytes(encoded)
            self.assertEqual(shape.sha256(raw), digest)
            observation = shape.geometry_observation(
                raw, *geometry, row, col, None, None
            )
            self.assertNotIn("official_verified", observation)
            self.assertEqual(observation["observed_shape"], list(geometry))
            self.assertEqual(observation["observed_tile"], {"row": row, "col": col})
            self.assertTrue(observation["tile_matches"] and observation["tile_valid"])

    def test_truncated_trailing_and_inconsistent_indices(self):
        raw = proof_bytes(GEO1_PROOF)
        offsets = shape.inspect_proof(raw)["bt"]
        changed = bytearray(raw)
        changed[offsets["total_leaves_offset"] - 8] ^= 1
        for data in (
            raw[:20],
            raw[:-1],
            raw + b"garbage",
            raw + raw[:32],
            bytes(changed),
        ):
            with (
                self.subTest(size=len(data)),
                self.assertRaises((ValueError, ReplayError)),
            ):
                shape.geometry_observation(data, *shape.GEO1, None, None, None, None)

    def test_reject_ambiguous_job_or_tile_before_launch(self):
        with mock.patch.object(shape, "run_command") as launch:
            for change in (
                {"tile_row": 0},
                {"tile_row": False, "tile_col": 0},
                {"tile_row": 0, "tile_col": 6016},
                {"tile_row": 0, "tile_col": 1},
                {"geometry": (1536.0, 6016)},
                {"geometry": (3072, 6016)},
                {"header": HEADER + " "},
                {"cert_version": 3.0},
                {"cert_version": 2},
                {"nbits": "0x"},
                {"commitment_b": "00"},
            ):
                with self.subTest(change=change), self.assertRaises(ReplayError):
                    validate(**change)
            launch.assert_not_called()

    def test_malformed_report_never_launches(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(shape, "run_command") as launch,
        ):
            path = Path(tmp) / "report.json"
            for data in (
                b'{"passed":true,"passed":false}',
                b"[]",
                b'{"passed":true}',
                b"null",
            ):
                path.write_bytes(data)
                with self.assertRaises(ReplayError):
                    validate(build_report=path)
            launch.assert_not_called()


class OfficialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (CHECKER.is_file() and BUILD.is_file()):
            if (
                "NEURO_GB202_REFERENCE" in os.environ
                or "NEURO_PROOF_BUILD_REPORT" in os.environ
            ):
                raise FileNotFoundError("Explicit checker or build report is missing")
            raise unittest.SkipTest(
                "Pinned checker and build report required for official tests"
            )

    def test_positive_geometry_and_official_verification(self):
        for encoded, geometry in (
            (GEO1_PROOF, shape.GEO1),
            (BASELINE_PROOF, shape.BASELINE),
        ):
            result = validate(encoded, geometry)
            self.assertTrue(result["passed"])
            observation = result["observation"]
            self.assertTrue(observation["official_verified"])
            self.assertEqual(observation["checker_sha256"], shape.CHECKER_SHA256)
            self.assertEqual(
                observation["header_sha256"], shape.sha256(bytes.fromhex(HEADER))
            )
            for key in ("tile_matches", "commitment_a_matches", "commitment_b_matches"):
                self.assertIsNone(observation[key])

    def test_swapped_shapes_both_ways(self):
        for encoded, wrong in (
            (GEO1_PROOF, shape.BASELINE),
            (BASELINE_PROOF, shape.GEO1),
        ):
            with self.assertRaises(shape.ProofShapeError) as caught:
                validate(encoded, wrong)
            observation = caught.exception.observation
            self.assertTrue(observation["official_verified"])
            self.assertFalse(observation["shape_matches"])

    def test_exact_corner_and_independent_axis_errors(self):
        result = validate(LAST_PROOF, nbits=CORNER_TARGET, tile_row=1528, tile_col=6000)
        self.assertTrue(result["observation"]["tile_matches"])
        self.assertEqual(
            result["observation"]["official_verifier"]["proof_bytes"], 100656
        )
        for row, col in ((1520, 6000), (1528, 5984)):
            with self.assertRaises(shape.ProofShapeError) as caught:
                validate(LAST_PROOF, nbits=CORNER_TARGET, tile_row=row, tile_col=col)
            self.assertFalse(caught.exception.observation["tile_matches"])
            self.assertTrue(caught.exception.observation["official_verified"])

    def test_independent_roots_bind_synthetic_inputs(self):
        # Recovery oracle, index 0 with its normal seed. GEO1 corner uses
        # index 63 with the zero seed from gb202geo1_test.cpp.
        a0 = "fdcabbfe31b32dacf6908fabab85ace4c0d9fced942c0d6fa0fd334581282726"
        a63 = "db6b20067f47af77e5e0648b4c8df460eef060541c77dbc8f49b9c935dcf4c8a"
        b5120 = "3e740d8cc7ffab83f39c63d23ce93a8092914a9952c4e6a40d673bc6bd606c60"
        b6016 = "2d612b386351faaa48849c957744b49c47a2ef8ac5b158251ec32998d6fdc98c"
        for encoded, grid, target, a, b in (
            (BASELINE_PROOF, shape.BASELINE, TARGET, a0, b5120),
            (GEO1_PROOF, shape.GEO1, TARGET, a0, b6016),
            (LAST_PROOF, shape.GEO1, CORNER_TARGET, a63, b6016),
        ):
            with self.subTest(grid=grid, target=target):
                evidence = validate(
                    encoded, grid, nbits=target, commitment_a=a, commitment_b=b
                )["observation"]
                self.assertTrue(evidence["commitment_a_matches"])
                self.assertTrue(evidence["commitment_b_matches"])
        # Correct index and dimensions but the recovery seed instead of zero.
        recovery_a63 = (
            "32ede061b3c323483c486ed1977744a2bf74366a4286dd86c7d06db3d2bb305a"
        )
        with self.assertRaises(shape.ProofShapeError) as caught:
            validate(
                LAST_PROOF,
                nbits=CORNER_TARGET,
                commitment_a=recovery_a63,
                commitment_b=b6016,
            )
        evidence = caught.exception.observation
        self.assertTrue(evidence["official_verified"])
        self.assertFalse(evidence["commitment_a_matches"])
        self.assertTrue(evidence["commitment_b_matches"])

    def test_each_commitment_is_checked(self):
        for key in ("commitment_a", "commitment_b"):
            with self.assertRaises(shape.ProofShapeError) as caught:
                validate(**{key: "00" * 32})
            self.assertFalse(caught.exception.observation[key + "_matches"])

    def test_changed_header_requires_a_real_verdict(self):
        changed = bytes([bytes.fromhex(HEADER[:2])[0] ^ 1]).hex() + HEADER[2:]
        with self.assertRaises(ReplayError):
            validate(header=changed)

    def test_identity_failures_precede_process(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(shape, "run_command") as launch,
        ):
            work = Path(tmp)
            marker = work / "not-a-checker"
            marker.write_bytes(b"synthetic identity mismatch")
            with self.assertRaises(ReplayError):
                validate(reference=marker)
            bad = work / "bad.json"
            for key in ("reference_commit", "stub_used", "sha256"):
                build = json.loads(BUILD.read_bytes())
                if key == "reference_commit":
                    build["config"][key] = "0" * 40
                elif key == "stub_used":
                    build[key] = True
                else:
                    build["artifacts"]["reference_checker"][key] = shape.sha256(
                        marker.read_bytes()
                    )
                bad.write_text(json.dumps(build))
                with self.assertRaises(ReplayError):
                    validate(
                        reference=marker if key == "sha256" else CHECKER,
                        build_report=bad,
                    )
            launch.assert_not_called()

    def test_cli_relative_paths_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            proof = work / "proof.b64"
            proof.write_bytes(base64.b64encode(proof_bytes(LAST_PROOF)) + b"\n")
            output = work / "result.json"
            argv = [
                sys.executable,
                "-IBS",
                shape.__file__,
                "--proof",
                proof.name,
                "--rows",
                "1536",
                "--cols",
                "6016",
                "--header-hex",
                HEADER,
                "--cert-version",
                "3",
                "--nbits",
                CORNER_TARGET,
                "--reference",
                os.path.relpath(CHECKER, work),
                "--build-report",
                os.path.relpath(BUILD, work),
                "--output",
                output.name,
            ]

            def run():
                return subprocess.run(
                    argv, cwd=work, capture_output=True, timeout=25, check=False
                )

            first = run()
            self.assertEqual(first.returncode, 0, first.stderr)
            report = json.loads(output.read_bytes())
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["schema"], shape.SCHEMA)
            argv[-1] = "mismatch.json"
            argv[argv.index("--cols") + 1] = "5120"
            self.assertEqual(run().returncode, 1)
            mismatch = json.loads((work / argv[-1]).read_bytes())
            self.assertFalse(mismatch["passed"])
            self.assertTrue(mismatch["observation"]["official_verified"])
            self.assertFalse(mismatch["observation"]["shape_matches"])
            argv[-1] = output.name
            proof.write_bytes(b"!")
            self.assertEqual(run().returncode, 1)
            self.assertEqual(json.loads(output.read_bytes()), report)


if __name__ == "__main__":
    unittest.main()
