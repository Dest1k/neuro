"""CPU tests for cache invalidation and complete-line resume."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark import run as benchmark_run
from prefix import PrefixReplay, full_demo, tail_demo

GEN_A = "a" * 32
GEN_B = "b" * 32


def commands(last=12):
    return {seq: (seq * 10, seq * 10 + 1, 0) for seq in range(1, last + 1)}


def record(seq, generation=GEN_A, tiles=7):
    return f"D {seq} {generation} {tiles}\n".encode()


class PrefixCache(unittest.TestCase):
    def test_reuse_is_exact_and_result_mutation_is_isolated(self):
        cache = PrefixReplay()
        output = record(6) + b"P progress\n" + record(12)
        first = cache.replay(output, GEN_A, commands(), full_demo, tail_demo)
        self.assertEqual(cache.full_calls, 1)
        first.events[6] = "caller mutation"
        second = cache.replay(output, GEN_A, commands(), full_demo, tail_demo)
        self.assertEqual(cache.full_calls, 1)
        self.assertEqual(cache.tail_calls, 1)
        self.assertEqual(second.events[6], (6,))
        appended = output + b"P one more row\n"
        third = cache.replay(appended, GEN_A, commands(), full_demo, tail_demo)
        expected = full_demo(appended, GEN_A, commands())
        self.assertEqual(third, expected)
        corrupted = deepcopy(expected)
        corrupted.last_seq = 0
        self.assertNotEqual(third, corrupted)
        self.assertEqual(cache.full_calls, 1)

    def test_same_length_prefix_replacement_never_returns_stale_success(self):
        cache = PrefixReplay()
        output = record(6) + record(12)
        cache.replay(output, GEN_A, commands(), full_demo, tail_demo)
        replaced = output.replace(b" 7\n", b" 8\n", 1)
        self.assertEqual(len(replaced), len(output))
        with self.assertRaises(ValueError):
            cache.replay(replaced, GEN_A, commands(), full_demo, tail_demo)
        self.assertEqual(cache.full_calls, 2)
        self.assertEqual(cache.tail_calls, 0)

    def test_truncation_discards_cached_later_events(self):
        cache = PrefixReplay()
        cache.replay(record(6) + record(12), GEN_A, commands(), full_demo, tail_demo)
        shortened = cache.replay(record(6), GEN_A, commands(), full_demo, tail_demo)
        self.assertEqual(set(shortened.events), {6})
        self.assertEqual(shortened.last_seq, 6)
        self.assertEqual(cache.full_calls, 2)
        self.assertEqual(cache.tail_calls, 0)

    def test_generation_change_requires_full_validation(self):
        cache = PrefixReplay()
        cache.replay(record(6), GEN_A, commands(), full_demo, tail_demo)
        with self.assertRaises(ValueError):
            cache.replay(record(6), GEN_B, commands(), full_demo, tail_demo)
        changed = cache.replay(record(6, GEN_B), GEN_B, commands(), full_demo, tail_demo)
        self.assertEqual(changed.generation, GEN_B)
        self.assertEqual(cache.full_calls, 3)
        self.assertEqual(cache.tail_calls, 0)

    def test_control_line_crossing_read_block_boundary(self):
        cache = PrefixReplay()
        prefix = record(6)
        cache.replay(prefix, GEN_A, commands(), full_demo, tail_demo)
        addition = record(12)
        partial = prefix + addition[:5]
        self.assertNotEqual(len(prefix) % 8, 0)
        with self.assertRaises(ValueError):
            cache.replay(partial, GEN_A, commands(), full_demo, tail_demo)
        completed = cache.replay(prefix + addition, GEN_A, commands(), full_demo, tail_demo)
        self.assertEqual(set(completed.events), {6, 12})
        self.assertEqual(cache.tail_calls, 1)
        self.assertEqual(cache.full_calls, 2)

    def test_commands_and_variant_are_part_of_identity(self):
        cache = PrefixReplay()
        output = record(6)
        cache.replay(output, GEN_A, commands(), full_demo, tail_demo, variant="wire-1")
        changed_variant = cache.replay(output, GEN_A, commands(), full_demo, tail_demo)
        self.assertEqual(set(changed_variant.events), {6})
        self.assertEqual(cache.full_calls, 2)
        changed = commands()
        changed[6] = (60, 61, 1)
        with self.assertRaises(ValueError):
            cache.replay(output, GEN_A, changed, full_demo, tail_demo, variant="wire-1")
        self.assertEqual(cache.tail_calls, 0)

    def test_benchmark_counts_actual_line_visits(self):
        result = benchmark_run(rounds=1, calls=2)
        self.assertEqual(result["lines_per_first_scan"], 1501)
        self.assertEqual(result["full_line_visits"], 3003)
        self.assertEqual(result["cached_line_visits"], 1502)
        self.assertAlmostEqual(result["line_visit_reduction"], 1 - 1502 / 3003)
        self.assertGreater(result["median_speedup"], 0)


if __name__ == "__main__":
    unittest.main()
