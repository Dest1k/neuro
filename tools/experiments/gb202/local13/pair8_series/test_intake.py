"""Reuse the nine READY7 checks. A successful intake must now leave direct untouched."""
from pathlib import Path
import runpy
import sys
import unittest


previous = runpy.run_path(str(Path(__file__).resolve().parent.parent / "pair8_intake" / "test_intake.py"))


class IntakeTest(previous["IntakeTest"]):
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
        self.env["direct"].assert_not_called()


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    IntakeTest.functions = previous["extract"](Path(sys.argv.pop(1)))
    unittest.main()
