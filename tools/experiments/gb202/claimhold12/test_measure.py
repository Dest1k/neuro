"""Offline checks for the association between rollover, drain and resume."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import validate

GENERATION = "0123456789abcdef0123456789abcdef"
TRACE = (
    f"NDRAIN2 1 1 0 0 0 2 0 {GENERATION}\n"
    "NRESUME1 2 4 3 0\n"
    f"NDRAIN2 3 18 5 6 7 20 3932160 {GENERATION}\n"
    "NRESUME1 4 30 28 7\n"
).encode()
RESULT = dict(
    schema="neuro.claimhold12.result.v2", mode="postclaim",
    file_entry=8, hold_start=9, hold_end=10, file_call=11, file_return=12,
    dir_entry=13, dir_return=14, read3=17, drop3=19, ack3=21,
    ack_write_begin=22, received3=23, ack_write_end=24, permit3=25,
    grant4=26, read4=27, compute65=29, calls=65, calls_at_ack=64,
    attempts=65, drops=2, series=2, permit_result=0, prototype_result=0,
    cancelled=0, resume_index=0, next_index=1,
)


class Rollover(unittest.TestCase):
    def read(self, trace=TRACE, **changes):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "events.log").write_bytes(trace)
            r = dict(RESULT, **changes)
            (root / "result.json").write_text(json.dumps(r))
            return validate(root, r["mode"])

    def test_receive_can_precede_writer_return(self):
        r = self.read()
        self.assertEqual((r["hold_to_internal_ack_ns"], r["hold_to_capture_ns"],
                          r["hold_to_received_ns"]), (11, 12, 14))

    def test_control_preserves_cached_cancellation(self):
        r = self.read(mode="barrier", permit3=16, permit_result=1, prototype_result=-1,
                      cancelled=1, resume_index=1, next_index=2)
        self.assertEqual(r["dir_return_to_read_ns"], 3)

    def test_reject_inconsistent_engine(self):
        for field, value in (("dir_return", 18), ("file_call", 9), ("ack3", 19),
                             ("drop3", 21), ("calls_at_ack", 65), ("resume_index", 1),
                             ("permit3", 16), ("next_index", 2), ("compute65", 27)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.read(**{field: value})

    def test_reject_damaged_wire(self):
        for trace in (TRACE[:-1], TRACE + TRACE, TRACE.replace(b"3932160", b"3932159"),
                      TRACE.replace(b"28 7", b"28 6"), TRACE.replace(b"abcdef", b"abcdee")):
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                self.read(trace)


if __name__ == "__main__":
    unittest.main()
