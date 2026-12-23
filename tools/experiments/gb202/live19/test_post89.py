"""CPU-only POST89 counterexamples and the published SPANS88 subset."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from post89 import (FRESH26_NS, HOLD_NS, READ_NS, check_limits, legacy_sequence,
                    simplified_sequence, spans88_facts)


class Post89(unittest.TestCase):
    def test_change_during_parallel_blocks_grant_without_early_trio(self):
        for simplified in (False, True):
            with self.subTest(simplified=simplified):
                state = {"demand": False}
                events = []

                def early():
                    events.append("early")
                    assert not state["demand"]

                def parallel():
                    events.append("parallel")
                    state["demand"] = True

                def final():
                    events.append("final")
                    assert not state["demand"], "new demand must revoke"

                def hold():
                    events.append("hold")

                def grant():
                    events.append("grant")

                with self.assertRaises(AssertionError):
                    if simplified:
                        simplified_sequence(parallel, final, hold, grant)
                    else:
                        legacy_sequence(early, parallel, final, hold, grant)
                self.assertNotIn("hold", events)
                self.assertNotIn("grant", events)
                self.assertEqual("early" in events, not simplified)

    def test_stable_sequence_keeps_final_hold_and_grant(self):
        for simplified in (False, True):
            with self.subTest(simplified=simplified):
                events = []
                callbacks = [lambda name=name: events.append(name)
                             for name in ("early", "parallel", "final", "hold", "grant")]
                if simplified:
                    simplified_sequence(*callbacks[1:])
                else:
                    legacy_sequence(*callbacks)
                expected = (["parallel", "final", "hold", "grant"] if simplified else
                            ["early", "parallel", "final", "hold", "grant"])
                self.assertEqual(events, expected)

    def test_existing_limits_have_no_extension(self):
        check_limits(FRESH26_NS - 1, READ_NS - 1, HOLD_NS - 1)
        for values in ((FRESH26_NS, 0, 0), (0, READ_NS, 0), (0, 0, HOLD_NS)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                check_limits(*values)

    def test_spans88_engine_is_overlapped_and_only_early_trio_is_redundant(self):
        path = Path(__file__).resolve().parents[4] / "docs/gb202-post89-input.json"
        result = spans88_facts(json.loads(path.read_text()))
        self.assertEqual(result["early_ns"], 1_415_338)
        self.assertEqual(result["final_ns"], 1_401_662)
        self.assertEqual(result["total_ns"], 169_603_900)
        self.assertTrue(result["engine_fully_overlapped"])


if __name__ == "__main__":
    unittest.main()
