"""Synthetic timestamps and counts, never a GPU or a control request."""
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "isolate64"), str(here.parents[2])]
from fleet_drain import _record_bytes
from pair_report import client_ns, compare_ns, group_handoff_ns, handoff_ns, local_rates
from rate_parts import rate_parts


def delivered_client(origin, wait):
    row = dict(ok=True, error_free=True, digest_match=True, prompt_tokens=371,
               completion_tokens=64, http_status=200, chunks=3, start_ns=origin,
               headers_sent_ns=origin+1, interim_ns=origin+2)
    body = origin + 2 + wait
    row.update(body_ns=body, sent_ns=body+1, headers_ns=body+2,
               content_first_ns=body+4, chunk_ns=[body+3, body+4, body+11],
               done_ns=body+12, body_end_ns=body+13, eof_ns=body+14, finish_ns=body+15)
    return row


class PairReport(unittest.TestCase):
    def test_exact_elapsed_rate_changes(self):
        samples = [dict(work=w, active_ns=t, elapsed_ns=t+p)
                   for w, t, p in product((0, 7, 2**64+1), (1, 13, 10**9), (0, 2, 10**9))]
        for a, b in product(samples, repeat=2):
            before = a.copy(), b.copy()
            parts = rate_parts(a, b)
            self.assertEqual(parts, {k: -v for k, v in rate_parts(b, a).items()})
            self.assertTrue(all(type(v) is Fraction for v in parts.values()))
            # Compare both ways of changing one factor at a time.
            def at(x, y):
                return Fraction(x["work"] * 10**9 * y["active_ns"],
                                x["active_ns"] * y["elapsed_ns"])
            self.assertEqual(parts["delta"], at(b, b) - at(a, a))
            self.assertEqual(2 * parts["active_effect"],
                             at(b, a) - at(a, a) + at(b, b) - at(a, b))
            self.assertEqual(parts["active_effect"] + parts["duty_effect"], parts["delta"])
            self.assertEqual(before, (a, b))

    def test_invalid_rate_inputs(self):
        ok = dict(work=10, active_ns=1, elapsed_ns=2)
        for bad in (None, {}, dict(ok, work=-1), dict(ok, work=True), dict(ok, active_ns=0),
                    dict(ok, active_ns=3), dict(ok, active_ns=True), dict(ok, elapsed_ns=2.0)):
            for a, b in ((bad, ok), (ok, bad)):
                with self.assertRaises(ValueError):
                    rate_parts(a, b)

    def test_wait_is_visible_to_client(self):
        base, shared = delivered_client(300, 10), delivered_client(9000, 40)
        delta = compare_ns(base, shared)
        self.assertEqual((delta["first_content"], delta["body_to_content"]), (30, 0))
        self.assertEqual((delta["to_eof"], delta["continue_to_body"]), (30, 30))
        self.assertEqual(client_ns(base)["stream_gap_max"], 7)
        for changes in (dict(ok=False), dict(digest_match=False), dict(completion_tokens=63),
                        dict(chunk_ns=[]), dict(start_ns=99999), dict(eof_ns=1)):
            with self.assertRaises(ValueError):
                compare_ns(base, dict(shared, **changes))

    def test_ledger_times_and_previous_completion(self):
        gen = "d" * 32
        raw = (f"NRESUME1 2 50 40 0\nNDRAIN2 3 102 40 42 50 103 61440 {gen}\n"
               f"NRESUME1 4 260 250 50\n").encode()
        frames = {2: (30, 31, 1000), 3: (100, 101, 0), 4: (240, 241, 1000)}
        events, counts = _record_bytes(raw, frames, generation=gen)
        result = handoff_ns(99, events[3], 104, 200, 240, events[4])
        self.assertEqual(result, dict(outstanding_work=0, to_ack=4, to_read=5,
                                      settled_to_grant=40, grant_to_first=20, settled_to_first=60))
        self.assertEqual(counts[3], 61440)
        with self.assertRaises(ValueError):
            handoff_ns(99, events[3], 104, 200, 240, [260, 250, 49])
        with self.assertRaises(ValueError):
            handoff_ns(99, events[3], 104, 250, 240, events[4])

    def test_repeated_holds_share_one_resume(self):
        gen = "d" * 32
        for n in range(1, 9):
            raw = ["NRESUME1 2 50 40 0"]
            frames = {2: (30, 31, 1000)}
            for i in range(n):
                t = 100 + 10*i
                raw.append(f"NDRAIN2 {3+i} {t+2} 40 42 50 {t+3} 61440 {gen}")
                frames[3+i] = (t, t+1, 0)
            raw.append(f"NRESUME1 {3+n} 260 250 50")
            frames[3+n] = (240, 241, 1000)
            events, _ = _record_bytes(("\n".join(raw)+"\n").encode(), frames, generation=gen)
            rows = [(99+i*10, events[3+i], 104+i*10) for i in range(n)]
            timing = group_handoff_ns(rows, 200, 240, events[3+n])
            self.assertEqual(timing["first"], handoff_ns(*rows[0], 200, 240, events[3+n]))
            self.assertEqual(timing["held_ns"], 101)
            self.assertEqual(timing["to_ack_ns"], (4,)*n)
            self.assertEqual(timing["to_read_ns"], (5,)*n)
            self.assertEqual(timing["first"]["settled_to_first"], 60)

    def test_disconnected_holds(self):
        first = (99, [102, 40, 42, 50, 103], 104)
        second = (104, (112, 40, 42, 50, 113), 114)
        self.assertEqual(group_handoff_ns([first, second], 200, 240, [260, 250, 50])
                         ["to_ack_ns"], (4, 9))
        for rows in ([], [first]*9, [list(first)], [(True, first[1], 104)],
                     [first, (103, second[1], 114)], [first, (110, [112, 41, 42, 50, 113], 114)],
                     [first, (110, [112, 40, 43, 50, 113], 114)], [first, (110, (), 114)],
                     [first, (110, second[1], 201)]):
            with self.assertRaises(ValueError):
                group_handoff_ns(rows, 200, 240, [260, 250, 50])
        for bad in (None, [260, 250, 49], [260, 239, 50]):
            with self.assertRaises(ValueError):
                group_handoff_ns([first, second], 200, 240, bad)

    def test_include_pause_in_denominator(self):
        rates = local_rates(61440, 100_000_000, 400_000_000)
        self.assertAlmostEqual(rates["active_th_s"], 0.3221225472)
        self.assertAlmostEqual(rates["elapsed_th_s"], 0.0805306368)
        with self.assertRaises(ValueError):
            local_rates(61440, 4, 3)


if __name__ == "__main__":
    unittest.main()
