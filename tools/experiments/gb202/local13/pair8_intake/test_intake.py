"""Simulate the two admission functions without importing a guest or starting a process."""
import ast
from pathlib import Path, PurePosixPath
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


def extract(path):
    site, = (ast.literal_eval(node.value) for node in ast.parse(path.read_bytes()).body
             if isinstance(node, ast.Assign) and len(node.targets) == 1
             and getattr(node.targets[0], "id", None) == "SITE")
    functions = [node for node in ast.parse(site).body
                 if isinstance(node, ast.FunctionDef) and node.name in ("stock", "intake")]
    if sorted(node.name for node in functions) != ["intake", "stock"]:
        raise ValueError("unexpected intake functions")
    return compile(ast.Module(body=functions, type_ignores=[]), "checked_site", "exec")


class FakeDirectory(PurePosixPath):
    def glob(self, pattern):
        if pattern != "trial*":
            raise ValueError("unexpected trial lookup")
        return ()


class IntakeTest(unittest.TestCase):
    functions = None

    def setUp(self):
        if self.functions is None:
            self.skipTest("supply the generated window.py")
        self.state = dict(benchmark_hold=False, gpu_unknown=False, unknown=[],
                          miner_resume_hold=False, miner_running=True, srb_state="running",
                          miner_paused=False, active=["private-active"], queued=["private-queued"])
        self.status = Mock(return_value=self.state)
        self.revoke = Mock(return_value=False)
        self.probe = Mock(return_value=SimpleNamespace(returncode=1))
        self.env = dict(ac=SimpleNamespace(status=self.status), status_ok=Mock(),
                        b=SimpleNamespace(frozen=Mock(return_value=0)),
                        os=SimpleNamespace(path=SimpleNamespace(lexists=self.revoke)),
                        d=FakeDirectory("/example"), resumed=Mock(return_value=5871),
                        sp=SimpleNamespace(run=self.probe, DEVNULL=-3), identities=Mock(),
                        topology=Mock(), collector=Mock(return_value="reader"),
                        text=Mock(return_value="inactive"), rules=Mock(return_value="syntax"),
                        ncheck=Mock(), direct=Mock())
        exec(self.functions, self.env)
        self.stock = self.env["stock"]
        self.intake = self.env["intake"]
        self.plan = {"issue": "trial"}

    def reject(self, **fields):
        expected = dict(revoked=False, benchmark_hold=False, gpu_unknown=False,
                        unknown_count=0, miner_resume_hold=False, miner_running=True,
                        running=True, resumed=None, probe_rc=None)
        expected.update(fields)
        with self.assertRaises(AssertionError) as caught:
            self.intake(self.plan)
        actual = caught.exception.intake_check
        self.assertEqual(actual, expected)
        for key in expected:
            self.assertIs(type(actual[key]), type(expected[key]))
        self.status.assert_called_once_with()
        self.env["status_ok"].assert_called_once_with(self.state)
        self.env["topology"].assert_not_called()
        self.env["ncheck"].assert_not_called()
        self.env["direct"].assert_not_called()

    def test_revocation_precedes_status(self):
        self.revoke.return_value = True
        with self.assertRaises(AssertionError) as caught:
            self.intake(self.plan)
        self.assertEqual(caught.exception.intake_check, {"revoked": True})
        self.revoke.assert_called_once_with(PurePosixPath("/example/REVOKE"))
        self.status.assert_not_called()
        self.probe.assert_not_called()
        self.env["topology"].assert_not_called()

    def test_unknown_uses_original_count_without_identifiers(self):
        self.state["unknown"] = ["private-one", "private-two"]
        self.status.side_effect = [self.state, dict(self.state, unknown=[])]
        self.reject(unknown_count=2)
        self.probe.assert_not_called()

    def test_early_refusals(self):
        for key, value, reason in (("benchmark_hold", True, "benchmark_hold"),
                                   ("gpu_unknown", True, "gpu_unknown"),
                                   ("miner_resume_hold", True, "miner_resume_hold"),
                                   ("miner_running", False, "miner_running"),
                                   ("srb_state", "stopping", "running")):
            with self.subTest(key=key):
                self.setUp()
                self.state[key] = value
                self.reject(**{reason: key not in ("miner_running", "srb_state")})
                self.env["resumed"].assert_not_called()
                self.probe.assert_not_called()

    def test_probe_match_and_failure_both_refuse(self):
        for rc in (0, 2, -9):
            with self.subTest(rc=rc):
                self.setUp()
                self.probe.return_value.returncode = rc
                self.reject(resumed=True, probe_rc=rc)
                self.probe.assert_called_once_with(["pgrep", "-x", "neuro_miner"],
                                                   stdout=-3, timeout=2)

    def test_unconfirmed_process_skips_probe(self):
        self.env["resumed"].return_value = 1
        self.reject(resumed=False)
        self.probe.assert_not_called()

    def test_frozen_allowed_only_before_final_check(self):
        self.env["b"].frozen.return_value = 1
        self.assertTrue(self.stock(False))
        self.env["b"].frozen.assert_not_called()
        self.assertFalse(self.stock())
        self.env["b"].frozen.return_value = 0
        self.state["miner_paused"] = True
        self.assertFalse(self.stock())
        self.state["miner_paused"] = False
        self.assertTrue(self.stock())

    def test_late_unknown_still_blocks(self):
        self.status.side_effect = [self.state, dict(self.state, unknown=["private-late"])]
        with self.assertRaises(AssertionError):
            self.intake(self.plan)
        self.assertEqual(self.status.call_count, 2)
        self.env["collector"].assert_called_once_with(self.plan)
        self.env["ncheck"].assert_not_called()
        self.env["direct"].assert_not_called()

    def test_active_trial_blocks(self):
        self.env["text"].return_value = "active"
        with self.assertRaises(AssertionError):
            self.intake(self.plan)
        self.env["ncheck"].assert_not_called()
        self.env["direct"].assert_not_called()

    def test_valid_frozen_intake_preserves_checks(self):
        self.env["b"].frozen.return_value = 1
        self.assertEqual(self.intake(self.plan), "reader")
        self.assertEqual(self.status.call_count, 2)
        self.env["identities"].assert_called_once_with()
        self.probe.assert_called_once()
        self.env["topology"].assert_called_once_with()
        self.env["collector"].assert_called_once_with(self.plan)
        self.env["rules"].assert_called_once_with({}, "reader")
        self.env["ncheck"].assert_called_once_with("syntax", True)
        self.env["direct"].assert_called_once_with()


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    IntakeTest.functions = extract(Path(sys.argv.pop(1)))
    unittest.main()
