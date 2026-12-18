"""Offline RGB, response and paired controls. Never calls a model."""
import base64
from collections import Counter
from dataclasses import replace
from importlib.util import find_spec
from io import BytesIO
from itertools import permutations
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import vision_borders as v


def completion(text, reason="stop"):
    return {"choices": [{"message": {"role": "assistant", "content": text},
                         "finish_reason": reason}]}


@unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "Pillow and NumPy required")
class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PIL import Image, ImageChops
        cls.image, cls.chops = Image, ImageChops
        cls.trials = list(v.matrix())

    def test_inventory(self):
        self.assertEqual(len({t.key for t in self.trials}), len(self.trials))
        self.assertEqual(len(self.trials), 498)
        for side in (576, 64):
            block = list(v.external(side))
            for border in v.BORDERS:
                for n, count in ((2, 12), (4, 24)):
                    rows = [r for r in block if r.family == "sequence" and r.border == border
                            and len(r.originals) == n]
                    self.assertEqual(len(rows), count)
                    self.assertEqual({r.expected for r in rows},
                                     {",".join(p) for p in permutations(v.PALETTE, n)})
                    for row in rows:
                        req = row.request("fixture")
                        self.assertEqual((req["seed"], req["max_tokens"], req["reasoning_effort"]),
                                         (1214, 80, "none"))
                        parts = req["messages"][0]["content"]
                        self.assertEqual(len(parts), 2*n+1)
                        for j, (png, name) in enumerate(zip(row.images(), row.expected.split(","))):
                            self.assertEqual(parts[2*j]["text"], f"Picture {j+1}: ")
                            self.assertEqual(self.image.open(BytesIO(png)).getpixel((side//2, side//2)),
                                             v.PALETTE[name])
                            self.assertEqual(base64.b64decode(parts[2*j+1]["image_url"]["url"].split(",")[1]), png)
                        self.assertIn(f"exactly {n} English words", parts[-1]["text"])
        self.assertEqual(Counter(t.family for t in self.trials if t.border == "none"),
                         dict(sequence=72, top1=2, positions=60, scan=8, board=8, document=8, photo=8))

    def test_ring_pixels_for_all_distinct_inputs(self):
        seen = set()
        for row in self.trials:
            side = row.size
            for original, png in zip(row.originals, row.images(), strict=True):
                key = (original, row.border)
                if key in seen:
                    continue
                seen.add(key)
                if row.border == "none":
                    self.assertEqual(png, original)
                    continue
                with self.image.open(BytesIO(original)) as a, self.image.open(BytesIO(png)) as b:
                    self.assertEqual(b.mode, "RGB")
                    self.assertEqual(a.size, (side, side))
                    self.assertEqual(b.size, a.size)
                    inside = (1, 1, side-1, side-1)
                    self.assertIsNone(self.chops.difference(a.crop(inside), b.crop(inside)).getbbox())
                    color = 255 if row.border == "white" else 0
                    for box in ((0, 0, side, 1), (0, side-1, side, side),
                                (0, 0, 1, side), (side-1, 0, side, side)):
                        self.assertEqual(b.crop(box).getextrema(), ((color, color),)*3)

    def test_baseline_preserved(self):
        for row in v.local():
            if row.border == "none":
                self.assertEqual(row.request("fixture"), row.position.request("fixture"))
            self.assertEqual(len(set(row.images())), row.position.n)
            self.assertTrue(v.score(row, completion(row.expected))["content_ok"])

    def test_practical_same_target(self):
        for side in (64, 576):
            rows = [t for t in self.trials if t.size == side and t.family in
                    ("scan", "document", "board", "photo")]
            for row in rows:
                if len(row.originals) != 2:
                    continue
                single, = (r for r in rows if r.family == row.family and r.border == row.border
                           and len(r.originals) == 1 and r.expected == row.expected)
                self.assertEqual(row.images()[1], single.images()[0])
                self.assertNotEqual(row.images()[0], single.images()[0])
                self.assertTrue(v.score(row, completion(row.expected))["content_ok"])

    def test_scoring_independent_dimensions(self):
        case = self.trials[0]
        self.assertEqual(case.expected, "RED,GREEN")
        for text, form, meaning in (("red, green", True, True), ("Red GREEN.", False, True),
                                    ("White, black", True, False), ("RED BLACK", False, False),
                                    ("BLUE,RED", True, False), ("Green Red", False, False),
                                    ("Unknown", False, None), ("", False, None)):
            r = v.score(case, completion(text))
            self.assertEqual((r["format_ok"], r["content_ok"]), (form, meaning))
            self.assertEqual(r["answer"], text)
        self.assertIsNone(v.score(case, completion(case.expected, "length"))["content_ok"])
        self.assertEqual(v.score(case, dict(completion(case.expected), error={}))["status"], "protocol")

    def test_top1_is_not_sampled_text(self):
        row = next(r for r in self.trials if r.family == "top1")
        req = row.request("model")
        self.assertEqual((req["max_tokens"], req["top_logprobs"]), (1, 10))
        self.assertTrue(req["logprobs"] and req["return_token_ids"])
        response = completion("Green", "length")
        self.assertEqual(v.score(row, response)["status"], "missing_logprobs")
        items = [dict(token="Green", logprob=-2), dict(token=" Yellow", logprob=-.2)]
        response["choices"][0]["token_ids"] = [37]
        response["choices"][0]["logprobs"] = {"content": [{"top_logprobs": items, "logprob": -2}]}
        scored = v.score(row, response)
        self.assertEqual(scored["answer"], "Green")
        self.assertEqual((scored["sampled_id"], scored["sampled_logprob"]), (37, -2))
        self.assertFalse(scored["sampled_content_ok"])
        self.assertTrue(scored["content_ok"])
        items[0]["logprob"] = -.2
        self.assertEqual(v.score(row, response)["status"], "tied")
        items[0]["logprob"] = float("nan")
        self.assertEqual(v.score(row, response)["status"], "missing_logprobs")

    def test_local_capture_and_pairing(self):
        cases = self.trials[:3]
        answers = iter((" Green, Red ", "red green", "???"))
        def exchange(request, **params):
            return completion(next(answers)), params["caches"], 0, 0
        with tempfile.TemporaryDirectory() as d:
            def capture(row):
                return v.capture(row, "model", exchange, d, stack="C", run="block1",
                                 phase="first", caches=(False, False))
            rows = [capture(r) for r in cases]
            with self.assertRaises(FileExistsError):
                capture(cases[0])
            self.assertEqual(len(list(Path(d).iterdir())), 3)
            for path in Path(d).iterdir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                info, answers_row, saved = map(json.loads, path.read_text().splitlines())
                self.assertEqual(answers_row["answers"], [saved["answer"]])
                self.assertEqual(info["trial"], saved["trial"])
                self.assertNotIn("base64", path.read_text())
            self.assertEqual(rows[0]["answer"], " Green, Red ")
            result = v.compare(cases, rows)
            self.assertEqual(result["sequence", 576, 2, "white"]["improved"], 1)
            self.assertEqual(result["sequence", 576, 2, "white"]["strict"], 0)
            self.assertEqual(result["sequence", 576, 2, "black"]["unresolved"], 1)
            for bad in (rows[:2], rows + [rows[0]], [dict(rows[0], phase="repeat"), *rows[1:]],
                        [dict(rows[0], content_ok=True), *rows[1:]],
                        [dict(rows[0], input_sha256="0"*64), *rows[1:]]):
                with self.assertRaises(ValueError):
                    v.compare(cases, bad)
            for modified in (replace(cases[1], originals=cases[1].originals[::-1]),
                             replace(cases[1], question="other"), replace(cases[1], expected="BLUE")):
                with self.assertRaisesRegex(ValueError, "unmodified"):
                    v.compare([cases[0], modified, cases[2]], rows)

    def test_only_matched_controls(self):
        cases = self.trials[:3]
        with tempfile.TemporaryDirectory() as d:
            def block(name, ids, prefix, mm, reported):
                def exchange(request, **params):
                    ids_now, n, hits, cached = next(conditions)
                    reply = completion(cases[0].expected if changed else "BLUE,RED")
                    reply["prompt_token_ids"] = ids_now
                    reply["usage"] = dict(prompt_tokens=2, prompt_tokens_details=dict(cached_tokens=cached))
                    return reply, params["caches"], n, hits
                ordinary = ([0, 1], 0, 0, 0)
                conditions = iter([ordinary, (ids, prefix, mm, reported), ordinary])
                rows = []
                for changed, r in enumerate(cases):
                    rows.append(v.capture(r, "model", exchange, d, stack="C", run=name,
                                          phase="first", caches=(True, True)))
                return v.compare(cases, rows)["sequence", 576, 2, "white"]
            for flag, ids, prefix, mm in (("unknown_cache", [0, 1], 0, None),
                                          ("different_cache", [0, 1], 1, 0),
                                          ("prompt_mismatch", [1, 0], 0, 0)):
                bucket = block(flag, ids, prefix, mm, prefix)
                self.assertEqual((bucket[flag], bucket["improved"], bucket["comparable"]), (1, 0, 0))
            self.assertEqual(block("good", [0, 1], 0, 0, 0)["improved"], 1)
            with self.assertRaises(ValueError):
                block("conflict", [0, 1], 1, 0, 0)
            with self.assertRaises(ValueError):
                block("bad", [True, 1], 0, 0, 0)

    def test_complete_round_trip_synthetic_only(self):
        with tempfile.TemporaryDirectory() as d:
            def fixture(request, **params):
                reply = completion(trial.expected)
                if trial.family == "top1":
                    reply = completion("Green", "length")
                    items = [dict(token="Yellow", logprob=-.1), dict(token="Green", logprob=-3)]
                    reply["choices"][0]["logprobs"] = {"content": [{"top_logprobs": items}]}
                return reply, params["caches"], 0, 0
            for trial in self.trials:
                v.capture(trial, "fixture", fixture, d, stack="A", run="offline",
                          phase="first", caches=(False, False))
            rows = [json.loads(p.read_bytes().splitlines()[-1]) for p in Path(d).glob("*.jsonl")]
            result = v.compare(self.trials, rows)
            self.assertEqual(sum(r["strict"] for r in result.values()), 498)
            self.assertEqual(sum(r["comparable"] for r in result.values()), 332)
            self.assertEqual(sum(r["sampled_scored"] for r in result.values()), 6)
            self.assertEqual(sum(r["sampled_correct"] for r in result.values()), 0)

    def test_capture_survives_mismatch_and_interruption(self):
        case = self.trials[0]
        with tempfile.TemporaryDirectory() as d:
            def run(callback, name):
                return v.capture(case, "model", callback, d, stack="A", run=name, phase="first",
                                 caches=(False, False))
            wrong = lambda *a, **k: (completion("raw."), (True, False), 100, 0)
            self.assertFalse(run(wrong, "one")["conditions_ok"])
            def fail(*a, **k):
                raise TimeoutError
            with self.assertRaises(TimeoutError):
                run(fail, "two")
            with self.assertRaises(FileExistsError):
                run(wrong, "two")
            self.assertTrue(any("raw." in p.read_text() for p in Path(d).iterdir()))
            Path(d).chmod(0o755)
            with self.assertRaises(ValueError):
                run(wrong, "three")


if __name__ == "__main__":
    unittest.main()
