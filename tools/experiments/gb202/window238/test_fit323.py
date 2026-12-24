# SPDX-License-Identifier: MIT
"""FIT323 byte arithmetic for A52 and B63 plus one archived size model.

Input sizes are already recorded. No payloads are reconstructed or compressed.
The model holds the command header width, other logs and reply overhead fixed.
"""
import json
from pathlib import Path
import unittest


DATA = json.loads(Path(__file__).with_name("fit323-relative.json").read_bytes())
LIMITS = DATA["limits_bytes"]
ACTUAL = DATA["actual"]
B63 = ACTUAL["B63"]
MODEL = DATA["model"]


def b85_length(size):
    return (5 * size + 3) // 4


def b64_length(size):
    return 4 * ((size + 2) // 3)


def fits_source(raw, command):
    return raw < LIMITS["source_json_lt"] and command < LIMITS["command_lt"]


def blocks(total):
    return (total + LIMITS["block_le"] - 1) // LIMITS["block_le"]


class Fit323(unittest.TestCase):
    def test_strict_source_limits(self):
        self.assertTrue(fits_source(262_143, 59_999))
        self.assertFalse(fits_source(262_144, 59_999))
        self.assertFalse(fits_source(262_143, 60_000))
        for run, members in (("A52", 12), ("B63", 13)):
            record = ACTUAL[run]
            self.assertEqual((record["stage"]["members"], record["ready"]["members"]), (3, members))
            for name in ("stage", "ready", "launch"):
                with self.subTest(run=run, command=name):
                    row = record[name]
                    self.assertLess(row["bytes"], LIMITS["command_lt"])
                    self.assertEqual(row["bytes"] + row["spare"], 59_999)
                    if name != "launch":
                        self.assertTrue(fits_source(row["raw"], row["bytes"]))
                        self.assertEqual(row["b85"], b85_length(row["bz2"]))
                        self.assertEqual(row["bytes"], row["other"] + row["b85"])

    def test_ready_fixed_header(self):
        # The maximum compressed length depends on all non-Base85 bytes.
        for run in ACTUAL.values():
            ready = run["ready"]
            header = ready["other"]
            room = LIMITS["command_lt"] - 1 - header
            maximum = 4 * room // 5
            self.assertEqual(maximum, ready["max_bz2_fixed_header"])
            self.assertTrue(fits_source(ready["raw"], header + b85_length(maximum)))
            self.assertFalse(fits_source(ready["raw"], header + b85_length(maximum + 1)))
            self.assertLess(ready["ready_sample"], LIMITS["command_lt"])
        ready = B63["ready"]
        self.assertEqual((ready["bytes"], ready["spare"]), (53_878, 6_121))
        self.assertEqual(LIMITS["command_lt"] - 1 - ready["ready_sample"], 6_101)
        self.assertEqual(LIMITS["source_json_lt"] - 1 - ready["raw"], 111_430)
        self.assertEqual((ready["other"], ready["max_bz2_fixed_header"]), (11_840, 38_527))
        self.assertEqual(ready["max_bz2_fixed_header"] - ready["bz2"], 4_897)

    def test_inclusive_file_limits(self):
        result = B63["result"]
        self.assertEqual(result["bytes"] - result["frames_value_bytes"], 13_937)
        for size, spare, limit, maximum in (
                (B63["worker_bytes"], B63["worker_spare"], "source_file_le", 131_072),
                (result["bytes"], result["spare"], "result_le", 8 * 1024**2)):
            self.assertLessEqual(size, LIMITS[limit])
            self.assertEqual(size + spare, maximum)
            self.assertEqual(maximum, LIMITS[limit])
            self.assertGreater(size + spare + 1, LIMITS[limit])

    def check_blocks(self, total, chunks, encoded, spare):
        # A third block changes the block count. It is not a size rejection.
        self.assertEqual(LIMITS["block_le"], 510_000)
        self.assertEqual(blocks(total), 2)
        self.assertEqual(chunks, [510_000, total - 510_000])
        self.assertEqual(encoded, [b64_length(size) for size in chunks])
        self.assertEqual(total + spare, 2 * LIMITS["block_le"])
        self.assertEqual(blocks(total + spare), 2)
        self.assertEqual(blocks(total + spare + 1), 3)

    def test_actual_return(self):
        archive = B63["archive"]
        self.assertEqual(archive["log_files"], 26)
        self.check_blocks(archive["total"], archive["chunks"], archive["base64"],
                          archive["spare_to_third"])
        start = archive["result_offset"]
        end = start + B63["result"]["bytes"]
        self.assertTrue(start < LIMITS["block_le"] < end <= archive["total"])
        self.assertEqual(archive["total"] - end, 12_847)
        # Separate strict limits for each command and compact reply.
        for sizes, limit in (("commands", "archive_command_lt"), ("compact", "compact_reply_lt")):
            self.assertEqual(len(archive[sizes]), len(archive["chunks"]) + 2)
            self.assertEqual(LIMITS[limit], 800_000)
            self.assertLess(max(archive[sizes]), LIMITS[limit])
        self.assertEqual(LIMITS["compact_reply_lt"] - 1 - max(archive["compact"]), 119_612)

    def test_model_source(self):
        source, ready = MODEL["source"], B63["ready"]
        self.assertEqual(source["added"], 8 * 1024)
        self.assertEqual(source["worker_bytes"], B63["worker_bytes"] + source["added"])
        self.assertLessEqual(source["worker_bytes"], LIMITS["source_file_le"])
        # JSON and compression deltas are specific to this recorded input.
        self.assertEqual(source["raw"] - ready["raw"], 8_320)
        self.assertLess(source["raw"], LIMITS["source_json_lt"])
        self.assertEqual(source["bz2"] - ready["bz2"], 7_994)
        self.assertEqual(source["b85"], b85_length(source["bz2"]))
        self.assertEqual(source["ready"], ready["other"] + source["b85"])
        self.assertIs(source["ready_ok"], fits_source(source["raw"], source["ready"]))
        self.assertIs(source["ready_ok"], False)
        self.assertEqual(source["ready_spare"], LIMITS["command_lt"] - 1 - source["ready"])
        self.assertEqual((source["ready"], source["ready_spare"]), (63_870, -3_871))

    def test_model_result(self):
        result, archive = MODEL["result"], B63["archive"]
        self.assertEqual(result["added"], 32 * 1024)
        self.assertEqual(result["bytes"], B63["result"]["bytes"] + result["added"])
        self.assertEqual(result["bytes"] + result["spare_8MiB"], LIMITS["result_le"])
        self.assertEqual(result["archive_bytes"], archive["total"] + result["added"])
        self.check_blocks(result["archive_bytes"], result["chunks"], result["b64"],
                          result["to_next_block"])
        self.assertEqual((result["spare_8MiB"], result["to_next_block"]), (7_920_890, 263_238))
        for actual, encoded, new, reply in zip(archive["compact"][1:-1], archive["base64"],
                                               result["b64"], result["compact_fixed_width"], strict=True):
            self.assertEqual(reply - new, actual - encoded)
            self.assertLess(reply, LIMITS["compact_reply_lt"])
        self.assertEqual(result["compact_fixed_width"], [680_387, 329_408])


if __name__ == "__main__":
    unittest.main()
