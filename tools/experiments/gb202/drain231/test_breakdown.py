# SPDX-License-Identifier: MIT
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from breakdown import breakdown, KEYS


def sample():
    hold = dict(name="warm_hold", last_ns=10, request_end_ns=12,
                workers={k: dict(done_ns=9) for k in KEYS})
    resume = dict(name="resume", frame=0, workers={
        k: dict(sequence=7, previous_done_ns=9, first_admitted_ns=18,
                first_done_ns=20 + int(k)) for k in KEYS})
    return dict(phases=[{}, {}, hold, resume], fresh_begin_ns=13, fresh_end_ns=16,
                frames=[dict(duty=[1000]*4, start_ns=17, sequences={k: 7 for k in KEYS})],
                group_handoff_ns={k: dict(first=dict(settled_to_grant=5,
                    grant_to_first=3 + int(k), settled_to_first=8 + int(k))) for k in KEYS})


class Check(unittest.TestCase):
    def test_partition(self):
        self.assertEqual(breakdown(sample()), dict(audit_ns=2, until_fresh_ns=1,
                         fresh_ns=3, until_grant_ns=1, grant_to_first_ns=[3, 4, 5, 6]))

    def test_wrong_boundary(self):
        w = sample()
        w["phases"][2]["request_end_ns"] = 11
        with self.assertRaises(ValueError):
            breakdown(w)

    def test_bad_evidence(self):
        for mutate in (lambda w: w.update(fresh_end_ns=19),
                       lambda w: w["group_handoff_ns"].pop("1"),
                       lambda w: w["frames"][0]["sequences"].update({"3": 8}),
                       lambda w: w["phases"][3]["workers"]["0"].update(previous_done_ns=3)):
            w = sample()
            mutate(w)
            with self.assertRaises(ValueError):
                breakdown(w)


if __name__ == "__main__":
    unittest.main()
