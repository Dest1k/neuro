"""Closed inputs only. No site or hardware access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from service_finish import classify_service, collect_service
from service_history import review_history
from test_service16 import encode, record


class Close17(unittest.TestCase):
    def collect(self, *, reject=None, fail=None):
        data = record()
        out = {k: v for k, v in data.items()
               if k not in ("first", "second", "first_direct", "second_direct",
                            "end_holders", "final", "missing_end", "stable")}
        if reject is not None:
            out["direct_history"][reject] = [
                ["sender", 10], ["paired", 20], ["paired", 30]]
            out["direct_owners"][reject] = [False, True, True]
            out["direct_flags"][reject] = [[[False, False]], [], []]
        calls = []

        def read(name):
            self.assertNotIn("first_direct", out)
            calls.append(name)
            if name == fail:
                raise OSError()
            return data[name]

        samples = iter(("first", "second"))
        collect_service(out, lambda: read(next(samples)), lambda: read("end_holders"),
                        lambda: read("final"), lambda: read("missing_end"),
                        lambda: read("stable"))
        self.assertEqual(calls, ["first", "second", "end_holders",
                                 "final", "missing_end", "stable"])
        classify_service(out, 1)
        return out

    def test_active_service(self):
        out = self.collect()
        self.assertFalse(out["first"]["front"])
        self.assertEqual(review_history(*encode(out), runtime=1), (2, 2))

    def test_first_or_second_owner_failure_keeps_final_facts(self):
        for i in range(2):
            out = self.collect(reject=i)
            self.assertEqual(out[("first_direct", "second_direct")[i]], "rejected")
            self.assertEqual(out[("second_direct", "first_direct")[i]], "paired")
            self.assertEqual(out["final"], record()["final"])
            self.assertEqual(out["end_holders"], record()["end_holders"])
            self.assertEqual(out["direct_history"][i][0][0], "sender")
            with self.assertRaises(ValueError):
                review_history(*encode(out), runtime=1)

    def test_failed_read_is_not_replaced(self):
        for key in ("first", "second", "end_holders", "final", "missing_end", "stable"):
            out = self.collect(fail=key)
            self.assertNotIn(key, out)
            self.assertEqual(out["read_errors"], {key: "OSError"})
            with self.assertRaises(ValueError):
                review_history(*encode(out), runtime=1)

    def test_misalignment(self):
        out = self.collect()
        out["direct_flags"].pop()
        classify_service(out, 1)
        with self.assertRaises(ValueError):
            review_history(*encode(out), runtime=1)

    def test_no_later_success_drops_the_other_failure(self):
        out = self.collect(reject=0, fail="final")
        self.assertEqual(out["first_direct"], "rejected")
        self.assertNotIn("final", out)
        self.assertTrue(out["stable"])
        with self.assertRaises(ValueError):
            review_history(*encode(out), runtime=1)


if __name__ == "__main__":
    unittest.main()
