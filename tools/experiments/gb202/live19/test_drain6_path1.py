"""Pure in-memory entry check. All names and effects are synthetic."""
from pathlib import PurePosixPath as Path
import unittest


def fixture(module, literal, events):
    here = Path(module).parent

    def issue():
        if here != Path(literal):
            raise ValueError("entry directory mismatch")
        events.append("spend boundary")

    return here, issue


class EntryPath(unittest.TestCase):
    def test_correct_directory_stale_entry_literal(self):
        events = []
        here, issue = fixture("current/controller.py", "previous", events)
        self.assertEqual(here, Path("current"))
        with self.assertRaisesRegex(ValueError, "entry directory mismatch"):
            issue()
        self.assertEqual(events, [])

    def test_binding_stays_exact(self):
        for folder in ("current", "previous", "copy/current", "current/nested"):
            with self.subTest(folder=folder):
                events = []
                _, issue = fixture(folder + "/controller.py", "current", events)
                if folder == "current":
                    issue()
                    self.assertEqual(events, ["spend boundary"])
                else:
                    with self.assertRaises(ValueError):
                        issue()
                    self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
