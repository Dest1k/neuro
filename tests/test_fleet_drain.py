"""Synthetic records for the initial stop ACK. No worker, GPU or network."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fleet_drain


class DrainRecordTests(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "output"

    def records(self, lines, commands, *, shutdown_ns=None):
        self.log.write_text("\n".join(lines) + "\n", encoding="ascii")
        return fleet_drain._records(self.log, commands, shutdown_ns=shutdown_ns)

    def fails(self, lines, commands, *, shutdown_ns=None):
        with self.assertRaises(ValueError):
            self.records(lines, commands, shutdown_ns=shutdown_ns)

    def test_initial_ack_must_not_precede_seen(self):
        self.fails(["NDRAIN1 1 110 0 0 0 109"], {2: (100, 120, 0)})

    def test_initial_ack_is_clock_boundary_for_resume(self):
        commands = {2: (100, 110, 0), 3: (120, 125, 1000)}
        self.fails(["NDRAIN1 1 110 0 0 0 150", "NRESUME1 3 140 130 0"], commands)
        result = self.records(
            ["NDRAIN1 1 110 0 0 0 150", "NRESUME1 3 160 155 0"], commands)
        self.assertEqual(result[3], [160, 155, 0])

    def test_initial_ack_is_clock_boundary_for_next_drain(self):
        commands = {2: (100, 180, 0)}
        self.fails(["NDRAIN1 1 110 0 0 0 150", "NDRAIN1 2 140 0 0 0 160"], commands)
        result = self.records(
            ["NDRAIN1 1 110 0 0 0 150", "NDRAIN1 2 150 0 0 0 160"], commands)
        self.assertEqual(result[2], [150, 0, 0, 0, 160])

    def test_initial_ack_is_clock_boundary_for_pipe_close(self):
        commands = {2: (100, 110, 0)}
        self.fails(["NDRAIN1 1 110 0 0 0 150", "NPIPE1 CLOSED 140"],
                   commands, shutdown_ns=130)
        self.records(["NDRAIN1 1 110 0 0 0 150", "NPIPE1 CLOSED 150"],
                     commands, shutdown_ns=130)

    def test_initial_equalities_are_allowed(self):
        commands = {2: (100, 110, 0), 3: (120, 125, 1000)}
        result = self.records(
            ["NDRAIN1 1 120 0 0 0 120", "NRESUME1 3 130 120 0"], commands)
        self.assertEqual(result[3], [130, 120, 0])
        result = self.records(
            ["NDRAIN1 1 120 0 0 0 120", "NDRAIN1 2 120 0 0 0 130"], commands)
        self.assertEqual(result[2], [120, 0, 0, 0, 130])

    def test_initial_ack_may_follow_next_command_start(self):
        commands = {2: (100, 110, 0), 3: (115, 120, 1000)}
        result = self.records(
            ["NDRAIN1 1 110 0 0 0 150", "NRESUME1 3 170 160 0"], commands)
        self.assertEqual(result[3], [170, 160, 0])

    def test_initial_record_is_optional(self):
        commands = {2: (100, 180, 0)}
        result = self.records(["NDRAIN1 2 110 0 0 0 120"], commands)
        self.assertEqual(result[2], [110, 0, 0, 0, 120])

    def test_initial_hold_cannot_gain_work_before_the_first_resume(self):
        trim = "NDRAIN1 1 110 0 0 0 150"
        commands = {2: (120, 130, 0), 3: (180, 190, 1000), 4: (220, 230, 0)}
        hold = "NDRAIN1 2 160 0 0 0 170"
        # A recorded initial hold fixes the previous completion at zero.
        self.fails([trim, "NDRAIN1 2 160 120 130 140 170"], commands)
        self.fails([trim, hold, "NRESUME1 3 210 200 140"], commands)
        self.fails([trim, hold, "NDRAIN1 4 240 200 205 210 250"], commands)
        result = self.records([trim, hold, "NRESUME1 3 210 200 0",
                               "NDRAIN1 4 240 200 205 210 250"], commands)
        self.assertEqual(set(result), {2, 3, 4})
        self.assertEqual(result[4][1:4], [200, 205, 210])

    def test_skipped_publications_do_not_imply_work(self):
        for first in (2, 1_700_000_000_000_000_001):
            with self.subTest(first=first):
                commands = {first: (100, 110, 1000), first + 1: (115, 125, 0),
                            first + 2: (130, 135, 500)}
                trim = f"NDRAIN1 {first - 1} 90 0 0 0 150"
                lines = [trim, f"NRESUME1 {first + 2} 170 150 0"]
                self.assertEqual(self.records(lines, commands), {first + 2: [170, 150, 0]})
                self.fails([trim, f"NRESUME1 {first + 2} 170 150 149"], commands)
                self.fails([trim, f"NRESUME1 {first + 2} 170 149 0"], commands)

    def test_duplicate_unknown_and_post_close_events_fail(self):
        trim = "NDRAIN1 1 110 0 0 0 150"
        commands = {2: (120, 130, 0)}
        self.fails([trim, trim], commands)
        self.fails([trim, "NDRAIN1 3 160 0 0 0 170"], commands)
        self.fails([trim, "NPIPE1 CLOSED 160", "NDRAIN1 2 170 0 0 0 180"],
                   commands, shutdown_ns=150)

    def test_renewed_zero_keeps_the_whole_acknowledged_attempt(self):
        commands = {2: (100, 105, 50), 3: (160, 165, 0), 4: (180, 185, 0),
                    5: (210, 215, 1000)}
        lines = ["NRESUME1 2 140 120 0", "NDRAIN1 3 170 120 130 140 175"]
        repeat = "NDRAIN1 4 190 120 130 140 195"
        resume = "NRESUME1 5 240 220 140"
        result = self.records(lines + [repeat, resume], commands)
        self.assertEqual(result[3][1:4], result[4][1:4])
        for change in ("121 130 140", "120 131 140", "140 140 140", "178 179 180"):
            with self.subTest(change=change):
                self.fails(lines + [f"NDRAIN1 4 190 {change} 195"], commands)
        self.fails(lines + [repeat, "NRESUME1 5 240 220 180"], commands)

    def test_initial_wrong_tag_marks_or_types_fail(self):
        commands = {2: (100, 180, 0)}
        for line in ("NRESUME1 1 120 110 0",
                     "NDRAIN1 1 110 1 0 0 120",
                     "NDRAIN1 1 110 0 1 0 120",
                     "NDRAIN1 1 110 0 0 1 120",
                     "NDRAIN1 1 110 0 0 0 -1",
                     "NDRAIN1 1 110 0 0 0 120 extra"):
            with self.subTest(line=line):
                self.fails([line], commands)

    def test_pipe_and_file_sequences_keep_their_numbers(self):
        for first in (2, 1001):
            with self.subTest(first=first):
                commands = {first: (100, 150, 0), first + 1: (150, 190, 1000)}
                result = self.records(
                    [f"NDRAIN1 {first - 1} 110 0 0 0 120",
                     f"NDRAIN1 {first} 130 0 0 0 140",
                     f"NRESUME1 {first + 1} 160 150 0"], commands)
                self.assertEqual(set(result), {first, first + 1})
                self.assertEqual(result[first], [130, 0, 0, 0, 140])
                self.assertEqual(result[first + 1], [160, 150, 0])


if __name__ == "__main__":
    unittest.main()
