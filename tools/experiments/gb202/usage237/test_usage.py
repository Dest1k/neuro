# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from usage import summarize


def feed(counts=(0, 2, 5, 5)):
    for i, count in enumerate(counts):
        obj = {"id": "test-key", "choices": []}
        if i < 3:
            obj["choices"] = [dict(index=0, delta={"content": "opaque" if i else ""},
                                   finish_reason="length" if i == 2 else None)]
        if count is not None:
            obj["usage"] = dict(prompt_tokens=7, completion_tokens=count, total_tokens=7+count)
        yield json.dumps(obj).encode(), [10, 14, 25, 30][i]
    yield b"[DONE]", 31


def run(events):
    return summarize(events, 2, "test-key", 5)


class Usage(unittest.TestCase):
    def test_grouped(self):
        r = run(feed())
        self.assertEqual(r["counter_mode"], "continuous")
        self.assertEqual(r["token_increments"], [2, 3])
        self.assertEqual(r["increment_histogram"], {2: 1, 3: 1})
        self.assertEqual(r["visible_gaps_ns"], [11])
        self.assertEqual((r["first_content_ns"], r["done_ns"]), (12, 29))
        self.assertNotIn("opaque", str(r))
        self.assertNotIn("test-key", str(r))

    def test_incomplete(self):
        for values, mode in [((None, None, None, 5), "final_only"),
                             ((0, None, 5, 5), "partial"), ((0, 2, 4, 5), "partial")]:
            r = run(feed(values))
            self.assertEqual(r["counter_mode"], mode)
            self.assertNotIn("token_increments", r)

    def test_failure_after_text_or_terminal(self):
        items = list(feed())
        for bad in (items[:-1], items[:-2] + items[-1:], items + items[-1:],
                    items[:3] + [(b'{"error":"late"}', 28)] + items[3:]):
            with self.assertRaises(ValueError):
                run(bad)

    def test_invalid_series(self):
        for counts in [(0, 3, 2, 5), (0, True, 5, 5), (0, 2, 5, 6), (0, 2, 5, None)]:
            with self.assertRaises(ValueError):
                run(feed(counts))
        for mutation in (lambda s: (s.replace(b"test-key", b"other"), 14),
                         lambda s: (s, 9), lambda s: (b'{"error":0,' + s[1:], 14),
                         lambda s: (b'{"id":"test-key",' + s[1:], 14)):
            items = list(feed())
            items[1] = mutation(items[1][0])
            with self.assertRaises(ValueError):
                run(items)

    def test_equal_stamps(self):
        self.assertEqual(run((raw, 42) for raw, _ in feed())["increment_gaps_ns"], [0])


if __name__ == "__main__":
    unittest.main()
