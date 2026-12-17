"""Synthetic TP4 acknowledgement and hit timing records."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fleet_hit_timing import SLOW_ACK_NS, STAGES, parse_hits, summarize_slowest


def hit(done, durations=(100, 100, 100, 100, 100, 100)):
    times = [done]
    for duration in durations:
        times.append(times[-1] + duration)
    return times


def worker(device, pid, done, seen, ack):
    return dict(device=device, pid=pid, last_done_ns=done,
                hold_seen_ns=seen, drained_ack_ns=ack)


def event(epoch, entry, workers):
    return dict(epoch=epoch, request_in_ns=entry, workers=workers)


class SlowAckTests(unittest.TestCase):
    def test_four_arbitrary_cards_choose_one_worst_and_clip_to_window(self):
        # All workers have a hit. Device 4 sees the hold last, but device 17
        # has the latest ACK. Entry clips its first stage.
        devices = [4, 9, 12, 17]
        hits = {}
        workers = []
        for device, done, ack in zip(devices, (1100, 1200, 1300, 1400),
                                     (2_000_000, 2_000_001, 2_000_002, 2_000_003)):
            hits[str(device)] = {done: hit(done)}
            seen = 2000 if device == 4 else done + 500
            workers.append(worker(device, 100 + device, done, seen, ack))
        result = summarize_slowest([event(3, 1450, workers)], hits)
        epoch = result["epochs"][0]
        self.assertEqual(epoch["pids"], [117])
        self.assertFalse(epoch["tie"])
        self.assertTrue(epoch["matched"])
        self.assertEqual(epoch["delay_ns"], 2_000_003 - 1450)
        self.assertEqual(epoch["matches"][0]["device"], 17)
        self.assertEqual(epoch["matches"][0]["window_start_ns"], 1450)
        self.assertEqual(epoch["window_ns"], 450)
        # done-to-before_proof is clipped by entry.
        self.assertEqual(epoch["matches"][0]["stage_ns"]["to_proof"], 100)
        self.assertEqual(epoch["matches"][0]["overlap_ns"]["to_proof"], 50)
        self.assertEqual(epoch["matches"][0]["overlap_ns"]["proof"], 100)
        self.assertEqual(epoch["matches"][0]["overlap_ns"]["verify"], 100)
        self.assertEqual(epoch["matches"][0]["overlap_ns"]["to_ledger"], 100)
        self.assertEqual(epoch["matches"][0]["overlap_ns"]["ledger"], 100)
        self.assertEqual(epoch["matches"][0]["overlap_ns"]["finish"], 0)
        self.assertEqual(epoch["matches"][0]["uncovered_ns"], 0)

    def test_foreign_and_near_done_are_not_matched(self):
        # Only card 1 has a hit at 500. A one-nanosecond miss is still a miss.
        hits = {"0": {501: hit(501)}, "1": {500: hit(500)}, "2": {}, "3": {}}
        drains = [
            event(1, 0, [worker(0, 10, 500, 1000, 1_000_000)]),
            event(2, 0, [worker(1, 11, 499, 1000, 1_000_001)]),
            event(3, 0, [worker(2, 12, 0, 1000, 1_000_002)]),
        ]
        result = summarize_slowest(drains, hits)
        self.assertEqual([e["matched"] for e in result["epochs"]], [False, False, False])
        self.assertTrue(all(e["unmatched"] for e in result["epochs"]))
        self.assertTrue(all(not e["matches"] for e in result["epochs"]))
        self.assertEqual(result["all"]["unmatched"], 3)
        self.assertEqual(result["all"]["matched"], 0)
        self.assertEqual(result["all"]["first_hit_epochs"], 0)
        self.assertEqual(result["all"]["later_hit_epochs"], 0)

    def test_tie_reports_every_pid_but_adds_no_stage_time(self):
        hits = {"2": {100: hit(100)}, "7": {200: hit(200)}}
        drains = [event(4, 0, [
            worker(2, 20, 100, 500, 6_000_000),
            worker(7, 70, 200, 600, 6_000_000),
        ])]
        result = summarize_slowest(drains, hits)
        epoch = result["epochs"][0]
        self.assertEqual(epoch["pids"], [20, 70])
        self.assertTrue(epoch["tie"])
        self.assertFalse(epoch["matched"])
        self.assertEqual(len(epoch["matches"]), 2)
        self.assertEqual(result["all"]["ties"], 1)
        self.assertEqual(result["all"]["matched"], 0)
        self.assertEqual(result["all"]["window_ns"], 0)
        self.assertEqual(result["all"]["overlap_ns"], {stage: 0 for stage in STAGES})
        self.assertEqual(result["all"]["uncovered_ns"], 0)

    def test_strict_five_ms_boundary_and_large_integer(self):
        hits = {"0": {}}
        drains = []
        for i in range(2):
            entry = 2**63 - 30_000_000 + i * 10_000_000
            done = entry + 100
            hits["0"][done] = hit(done)
            drains.append(event(i + 1, entry, [worker(0, 1, done, entry + 500,
                                                       entry + 5_000_000 + i)]))
        result = summarize_slowest(drains, hits)
        self.assertFalse(result["epochs"][0]["slow"])
        self.assertTrue(result["epochs"][1]["slow"])
        self.assertEqual(result["all"]["epochs"], 2)
        self.assertEqual(result["all"]["slow_epochs"], 1)
        self.assertEqual(result["slow"]["epochs"], 1)
        self.assertEqual(result["slow"]["matched"], 1)
        self.assertEqual(result["all"]["first_hit_epochs"], 1)
        self.assertEqual(result["all"]["later_hit_epochs"], 1)
        self.assertEqual(result["slow"]["first_hit_epochs"], 0)
        self.assertEqual(result["slow"]["later_hit_epochs"], 1)

        self.assertEqual(result["epochs"][1]["delay_ns"], 5_000_001)
        self.assertEqual(result["epochs"][1]["matches"][0]["done_ns"], done)
        self.assertEqual(result["epochs"][1]["matches"][0]["window_ns"], 400)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_parser_respects_worker_limit_and_output_after_shutdown(self):
        prefix = b"NPIPE1 CLOSED 5000\n"
        row = b"NHIT1 100 101 102 103 104 105 106\r\n"
        self.assertEqual(parse_hits(prefix + row, 1), {100: list(range(100, 107))})
        self.assertEqual(parse_hits(prefix, 0), {})
        for output, count in ((row, 0), (prefix, 1), (row * 2, 2), (row, True),
                              (row + b"NHIT1 OVERFLOW\n", 1), (row, 2049)):
            with self.subTest(count=count), self.assertRaises(ValueError):
                parse_hits(output, count)

    def test_uncovered_tail_and_stage_clipping(self):
        # Completion at 700 leaves a 100 ns uncovered tail.
        hits = {"0": {100: hit(100, (100, 100, 100, 100, 100, 100))}}
        drains = [event(1, 0, [worker(0, 1, 100, 800, 1_000_000)])]
        result = summarize_slowest(drains, hits)
        match = result["epochs"][0]["matches"][0]
        self.assertEqual(match["window_ns"], 700)
        self.assertEqual(match["overlap_ns"]["finish"], 100)
        self.assertEqual(match["uncovered_ns"], 100)
        self.assertEqual(sum(match["overlap_ns"].values()), 600)
        self.assertEqual(result["all"]["uncovered_ns"], 100)
        self.assertEqual(result["all"]["overlap_ns"]["finish"], 100)

        # Clip any stage that crosses the observation boundary.
        clipped_hits = {"0": {100: hit(100, (100, 100, 100, 100, 100, 100))}}
        clipped = summarize_slowest(
            [event(2, 0, [worker(0, 2, 100, 350, 1_000_000)])], clipped_hits)
        clipped_match = clipped["epochs"][0]["matches"][0]
        self.assertEqual(clipped_match["stage_ns"]["verify"], 100)
        self.assertEqual(clipped_match["overlap_ns"]["verify"], 50)
        self.assertEqual(clipped_match["window_ns"], 250)
        self.assertEqual(clipped_match["uncovered_ns"], 0)

    def test_summaries_count_each_epoch_once_and_separate_ties(self):
        hits = {
            "0": {100: hit(100)},
            "1": {200: hit(200)},
            "2": {300: hit(300)},
        }
        drains = [
            event(1, 0, [worker(0, 1, 100, 500, 6_000_000)]),          # slow, unique
            event(2, 0, [worker(1, 2, 200, 600, SLOW_ACK_NS)]),       # boundary, unique
            event(3, 0, [worker(2, 3, 999, 1100, 7_000_000)]),        # slow, no match
            event(4, 0, [worker(0, 4, 100, 500, 8_000_000),
                         worker(1, 5, 200, 600, 8_000_000)]),         # slow tie
        ]
        result = summarize_slowest(drains, hits)
        all_sum = result["all"]
        slow_sum = result["slow"]
        self.assertEqual(all_sum["epochs"], 4)
        self.assertEqual(all_sum["slow_epochs"], 3)
        self.assertEqual(all_sum["ties"], 1)
        self.assertEqual(all_sum["matched"], 2)
        self.assertEqual(all_sum["unmatched"], 1)
        self.assertEqual(all_sum["window_ns"], 800)
        self.assertEqual(all_sum["overlap_ns"]["to_proof"], 200)
        self.assertEqual(slow_sum["epochs"], 3)
        self.assertEqual(slow_sum["ties"], 1)
        self.assertEqual(slow_sum["matched"], 1)
        self.assertEqual(slow_sum["unmatched"], 1)
        self.assertEqual(slow_sum["window_ns"], 400)
        self.assertEqual(result["threshold_ns"], SLOW_ACK_NS)
        self.assertEqual(result["stages"], list(STAGES))

    def test_first_hit_index_uses_full_device_history_and_isolates_devices(self):
        # A warm-up hit on device 0 never appears in drains. Scramble
        # table insertion order and present the epochs out of order.
        history = b"".join(
            b"NHIT1 " + b" ".join(str(t).encode() for t in hit(done)) + b"\n"
            for done in (1000, 2000, 20_002_000))
        parsed = parse_hits(history, 3)
        hits = {"0": dict(reversed(parsed.items())), "1": {2000: hit(2000)}}
        drains = [
            event(3, 20_002_000, [worker(0, 10, 20_002_000, 20_002_500, 26_002_000)]),
            event(2, 10_002_000, [worker(1, 20, 2000, 10_002_500, 16_002_000)]),
            event(1, 2000, [worker(0, 10, 2000, 2500, 6_002_000)]),
        ]
        result = summarize_slowest(drains, hits)
        marks = [epoch["matches"][0] for epoch in result["epochs"]]
        self.assertEqual([mark["hit_index"] for mark in marks], [2, 0, 1])
        for mark in marks:
            self.assertIs(mark["first_hit"], mark["hit_index"] == 0)
        self.assertEqual(result["all"]["matched"], 3)
        self.assertEqual(result["all"]["first_hit_epochs"], 1)
        self.assertEqual(result["all"]["later_hit_epochs"], 2)
        self.assertEqual(result["all"]["first_hit_epochs"] +
                         result["all"]["later_hit_epochs"], result["all"]["matched"])

    def test_first_hit_tie_preserves_each_match_but_not_epoch_aggregates(self):
        hits = {"0": {100: hit(100), 1000: hit(1000)}, "1": {1200: hit(1200)}}
        drains = [event(4, 900, [
            worker(0, 10, 1000, 1500, 7_000_000),
            worker(1, 20, 1200, 1600, 7_000_000),
        ])]
        result = summarize_slowest(drains, hits)
        epoch = result["epochs"][0]
        self.assertTrue(epoch["tie"])
        self.assertFalse(epoch["matched"])
        self.assertEqual([mark["hit_index"] for mark in epoch["matches"]], [1, 0])
        self.assertEqual([mark["first_hit"] for mark in epoch["matches"]], [False, True])
        for group in ("all", "slow"):
            self.assertEqual(result[group]["first_hit_epochs"], 0)
            self.assertEqual(result[group]["later_hit_epochs"], 0)

    def test_first_hit_epochs_count_repeats_and_ignore_unmatched(self):
        hits = {"0": {100: hit(100)}}
        drains = [
            event(1, 0, [worker(0, 10, 100, 200, 6_000_000)]),
            event(2, 10_000_000, [worker(0, 10, 100, 10_000_300, 16_000_000)]),
            event(3, 20_000_000, [worker(0, 10, 20_000_100, 20_000_200, 26_000_000)]),
        ]
        result = summarize_slowest(drains, hits)
        self.assertEqual([epoch["matched"] for epoch in result["epochs"]],
                         [True, True, False])
        self.assertEqual([epoch["matches"][0]["hit_index"]
                          for epoch in result["epochs"][:2]], [0, 0])
        self.assertEqual([epoch["matches"][0]["first_hit"]
                          for epoch in result["epochs"][:2]], [True, True])
        self.assertEqual(result["all"]["matched"], 2)
        self.assertEqual(result["all"]["first_hit_epochs"], 2)
        self.assertEqual(result["all"]["later_hit_epochs"], 0)
        self.assertEqual(result["all"]["unmatched"], 1)
        self.assertEqual(result["slow"]["first_hit_epochs"], 2)
        self.assertEqual(result["slow"]["later_hit_epochs"], 0)

    def test_by_device_zero_one_and_drain_independence(self):
        empty = summarize_slowest([], {"0": {}})
        self.assertEqual(empty["by_device"]["0"], dict(
            count=0, first_stage_ns=None, later_count=0,
            later_p50_ns=None, later_max_ns=None))

        durations = (11, 12, 13, 14, 15, 16)
        one_times = hit(100, durations)
        no_drains = summarize_slowest([], {"7": {100: one_times}})
        one = no_drains["by_device"]["7"]
        self.assertEqual(one["count"], 1)
        self.assertEqual(one["first_stage_ns"], dict(zip(STAGES, durations)))
        self.assertEqual(one["later_count"], 0)
        self.assertIsNone(one["later_p50_ns"])
        self.assertIsNone(one["later_max_ns"])

        repeated = summarize_slowest([
            event(1, 0, [worker(7, 1, 100, 200, 6_000_000)]),
            event(2, 10_000_000, [worker(7, 1, 100, 10_000_200, 16_000_000)]),
        ], {"7": {100: one_times}})
        self.assertEqual(repeated["all"]["matched"], 2)
        self.assertEqual(repeated["by_device"], no_drains["by_device"])

    def test_by_device_later_rank_even_odd_and_large_timestamps(self):
        base = (1, 3, 5, 7, 9, 11)
        big = 2**53 + 101
        a = (11, 0, 31, 40, 53, 65)
        b = (21, 25, 29, 42, 63, 61)
        c = (17, 26, 35, 38, 51, 63)
        hits = {
            "0": {big: hit(big, base), big + 1000: hit(big + 1000, a),
                  big + 2000: hit(big + 2000, b)},
            "1": {big: hit(big, base), big + 1000: hit(big + 1000, b),
                  big + 2000: hit(big + 2000, a), big + 3000: hit(big + 3000, c)},
        }
        result = summarize_slowest([], hits)
        even = result["by_device"]["0"]
        odd = result["by_device"]["1"]
        self.assertEqual(even["count"], 3)
        self.assertEqual(even["first_stage_ns"], dict(zip(STAGES, base)))
        self.assertEqual(even["later_count"], 2)
        self.assertEqual(even["later_p50_ns"], dict(zip(STAGES, (11, 0, 29, 40, 53, 61))))
        self.assertEqual(even["later_max_ns"], dict(zip(STAGES, (21, 25, 31, 42, 63, 65))))
        self.assertEqual(odd["count"], 4)
        self.assertEqual(odd["first_stage_ns"], dict(zip(STAGES, base)))
        self.assertEqual(odd["later_count"], 3)
        self.assertEqual(odd["later_p50_ns"], dict(zip(STAGES, (17, 25, 31, 40, 53, 63))))
        self.assertEqual(odd["later_max_ns"], dict(zip(STAGES, (21, 26, 35, 42, 63, 65))))

    def test_by_device_one_later_hit_keeps_integer_precision(self):
        durations = (2**53 + 1, 0, 1, 2, 3, 4)
        log = b"".join(b"NHIT1 " + b" ".join(str(t).encode() for t in times) + b"\n"
                       for times in (hit(100), hit(1000, durations)))
        table = parse_hits(log, 2)
        profile = summarize_slowest([], {"7": table})["by_device"]["7"]
        self.assertEqual(profile["later_count"], 1)
        for key in ("later_p50_ns", "later_max_ns"):
            self.assertEqual(profile[key], dict(zip(STAGES, durations)))
            self.assertTrue(all(type(t) is int for t in profile[key].values()))

    def test_by_device_permutations_and_device_isolation(self):
        base = (10, 20, 30, 40, 50, 60)
        first = hit(100, base)
        second = hit(1000, tuple(value + 10 for value in base))
        third = hit(2000, tuple(value + 20 for value in base))
        one = hit(500, tuple(value + 30 for value in base))
        a = {"0": {2000: third, 100: first, 1000: second}, "1": {500: one}}
        b = {"1": {500: one}, "0": {1000: second, 100: first, 2000: third}}
        result_a = summarize_slowest([], a)
        result_b = summarize_slowest([], b)
        self.assertEqual(result_a["by_device"], result_b["by_device"])
        device = result_a["by_device"]["0"]
        self.assertEqual(device["count"], 3)
        self.assertEqual(device["first_stage_ns"], dict(zip(STAGES, base)))
        self.assertEqual(device["later_count"], 2)
        self.assertEqual(result_a["by_device"]["1"]["count"], 1)
        self.assertIsNone(result_a["by_device"]["1"]["later_p50_ns"])


if __name__ == "__main__":
    unittest.main()
