"""Independent offline checks. The injected callback never leaves the process."""
import base64
import json
from pathlib import Path
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import vision_positions as v


def reply(text, finish="stop", **extra):
    return {"choices": [{"finish_reason": finish,
                         "message": dict(role="assistant", content=text, **extra)}]}


def pixels(url):
    prefix, data = url.split(",", 1)
    if prefix != "data:image/png;base64":
        raise ValueError("unexpected URL")
    blob = base64.b64decode(data, validate=True)
    if blob[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("bad PNG")
    chunks = {}
    pos = 8
    for name in (b"IHDR", b"IDAT", b"IEND"):
        size, tag = struct.unpack_from(">I4s", blob, pos)
        end = pos + 8 + size
        crc, = struct.unpack_from(">I", blob, end)
        if name != tag or crc != zlib.crc32(blob[pos + 4:end]):
            raise ValueError("bad chunk")
        chunks[tag] = blob[pos + 8:end]
        pos = end + 4
    if pos != len(blob) or struct.unpack(">IIBBBBB", chunks[b"IHDR"]) != (64, 64, 8, 2, 0, 0, 0):
        raise ValueError("bad dimensions")
    raw = zlib.decompress(chunks[b"IDAT"])
    if len(raw) != 64 * 193 or any(raw[::193]):
        raise ValueError("bad scanlines")
    return raw


def color(raw):
    # Decode the swatch independently from the generator's table.
    r, g, b = raw[1:4]
    return {(True, False, False): "RED", (False, True, False): "GREEN",
            (False, False, True): "BLUE", (False, True, True): "CYAN",
            (True, False, True): "PURPLE", (True, True, False): "YELLOW"}[
                r > 100, g > 155, b > 155] if not 100 <= g <= 150 else "ORANGE"


def images(request):
    return [pixels(p["image_url"]["url"]) for p in request["messages"][0]["content"][:-1]]


def block(n, strategy, *, caches=(False, False), phase="first"):
    def exchange(payload, *, caches, phase):
        answer = strategy([color(raw) for raw in images(payload)])
        return reply(answer), caches, 0, 0
    return [v.probe(c, "fixture", exchange, stack="C", caches=caches, phase=phase)
            for c in v.matrix(n) if c.question == "edges"]


class VisionPositions(unittest.TestCase):
    def test_matrix_controls(self):
        for n in v.SIZES:
            cases = list(v.matrix(n))
            self.assertEqual(len(set(cases)), len(cases))
            core = [c for c in cases if c.question == "edges"]
            self.assertEqual(len(core), 5 if n == 4 else 7)
            base = images(core[0].request("fixture"))
            marks = {1, 2, n // 2, n - 1, n}
            self.assertEqual({int(c.change) for c in core if c.change.isdigit()}, marks)
            for c in cases:
                req = c.request("fixture")
                self.assertEqual(req, c.request("fixture"))
                self.assertFalse(req["chat_template_kwargs"]["thinking"])
                self.assertEqual(req["seed"], 1214)
                frames = images(req)
                self.assertEqual(len(frames), n)
                self.assertEqual(len(set(frames)), n)
                self.assertEqual(len(set(c.image_hashes())), n)
                self.assertEqual(tuple(map(color, frames)), c.colors)
                changed = {i for i, (a, b) in enumerate(zip(base, frames), 1) if a != b}
                if c.change == "background":
                    self.assertEqual(changed, set(range(1, n + 1)) - marks)
                elif c.change == "base":
                    self.assertEqual(changed, {n} if c.question in ("X", "O") else set())
                else:
                    self.assertEqual(changed, {int(c.change)})
                if c.question == "edges":
                    self.assertEqual(req["messages"][0]["content"][-1],
                                     core[0].request("fixture")["messages"][0]["content"][-1])
            self.assertEqual(v.Case(n).expected, "RED,YELLOW")
            self.assertEqual(v.Case(n, question="first_two").expected, "RED,BLUE")
            self.assertEqual(v.Case(n, question=f"index-{n}").expected, "YELLOW")
            if n <= 16:
                self.assertEqual(v.Case(n, question="full").expected, ",".join(map(color, base)))

    def test_last_glyph(self):
        x, o = [v.Case(8, question=g) for g in "XO"]
        a, b = [c.request("fixture")["messages"][0]["content"] for c in (x, o)]
        self.assertEqual(a[:-2], b[:-2])
        self.assertEqual(a[-1], b[-1])
        for case, center_ink, top_ink in ((x, True, False), (o, False, True)):
            raw = images(case.request("fixture"))[-1]
            self.assertEqual(raw[32 * 193 + 1 + 32 * 3] == 0, center_ink)
            self.assertEqual(raw[5 * 193 + 1 + 32 * 3] == 0, top_ink)
        self.assertTrue(v.check(x, reply("X"))["exact"])
        self.assertFalse(v.check(x, reply("O"))["semantic"])

    def test_distinguish_strategies(self):
        for n in v.SIZES:
            for label, i in [("edges", -1), ("first_two", 1), ("penultimate", -2)]:
                rows = block(n, lambda a: a[0] + "," + a[i])
                self.assertEqual(v.signatures(n, rows), [label])
            if n > 4:
                rows = block(n, lambda a: a[0] + "," + a[n // 2 - 1])
                self.assertEqual(v.signatures(n, rows), ["middle"])
                rows = block(n, lambda a: a[0] + "," + max(a, key=a.count))
                self.assertEqual(v.signatures(n, rows), ["plurality" if n == 8 else "majority"])
            self.assertEqual(v.signatures(n, block(n, lambda _: "RED,BLUE")), [])

    def test_score_and_invalid_protocol(self):
        c = v.Case(8)
        out = v.check(c, reply(" red, yellow "))
        self.assertTrue(out["semantic"])
        self.assertFalse(out["exact"])
        self.assertTrue(v.check(c, reply("RED,YELLOW\n"))["exact"])
        for text in ("RED,YELLOW,BLUE", "private RED,YELLOW", "RED", ""):
            score = v.check(c, reply(text))
            self.assertIsNone(score["parsed"])
            self.assertNotIn("private", json.dumps(score))
        for bad in (None, {}, {"choices": []}, reply("RED,YELLOW", "length"),
                    reply("RED,YELLOW", tool_calls=[{}]), reply(1)):
            with self.assertRaises(ValueError):
                v.check(c, bad)

    def test_cache_pairs_and_one_call(self):
        calls = []
        def adapter(req, *, caches, phase):
            calls.append(req)
            return reply("RED,YELLOW"), caches, None, int(caches[1] and phase == "repeat")
        rows = [v.probe(v.Case(4), "fixture", adapter, stack="A", caches=mode, phase=phase)
                for mode in v.CACHE_MODES for phase in ("first", "repeat")]
        self.assertEqual(len(calls), 8)
        self.assertTrue(all(x == calls[0] for x in calls))
        self.assertEqual(len({r["input_sha256"] for r in rows}), 1)
        self.assertNotIn("data:image", json.dumps(rows))
        self.assertIsNone(rows[0]["cached_tokens"])
        for obs, hits in [((True, True), 0), ((False, False), 1), ((False, False), -1)]:
            with self.assertRaises(ValueError):
                v.probe(v.Case(4), "fixture", lambda *a, **k: (reply("RED,YELLOW"), obs, hits, 0),
                        stack="A", caches=(False, False), phase="first")

    def test_same_input_separates_prefix_and_image_counts(self):
        counts = {(True, False): (128, None), (False, True): (None, 4),
                  (True, True): (128, 0), (False, False): (0, None)}

        def exchange(req, *, caches, phase):
            return reply("RED,YELLOW"), caches, *counts[caches]

        rows = [v.probe(v.Case(4), "fixture", exchange, stack="A", caches=mode, phase="first")
                for mode in counts]
        self.assertEqual(len({r["input_sha256"] for r in rows}), 1)
        self.assertEqual({r["caches"]: (r["cached_tokens"], r["cached_images"])
                          for r in rows}, counts)

    def test_same_input_can_change_semantic_without_raw_text(self):
        # Synthetic responses. The missing historical reply cannot be reconstructed.
        def exchange(req, *, caches, phase):
            if phase == "first":
                return reply(" red, blue "), caches, 0, None
            return reply("RED,YELLOW"), caches, 18432, None

        case = v.Case(100)
        first, repeat = [v.probe(case, "fixture", exchange, stack="A", caches=(True, True),
                                 phase=phase) for phase in ("first", "repeat")]
        self.assertEqual(first["input_sha256"], repeat["input_sha256"])
        self.assertEqual((first["parsed"], first["exact"], first["semantic"]),
                         ("RED,BLUE", False, False))
        self.assertEqual((repeat["parsed"], repeat["exact"], repeat["semantic"]),
                         ("RED,YELLOW", True, True))
        self.assertNotIn(" red, blue ", json.dumps(first))
        self.assertEqual((first["cached_tokens"], repeat["cached_tokens"]), (0, 18432))
        self.assertIsNone(first["cached_images"])
        self.assertIsNone(repeat["cached_images"])

    def test_signatures_isolate_phases_and_cache_modes(self):
        def edges(colors):
            return colors[0] + "," + colors[-1]

        first = block(4, lambda c: c[0] + "," + c[1], caches=(True, False))
        repeat = block(4, edges, caches=(True, False), phase="repeat")
        self.assertEqual([r["input_sha256"] for r in first],
                         [r["input_sha256"] for r in repeat])
        self.assertEqual(v.signatures(4, first), ["first_two"])
        self.assertEqual(v.signatures(4, repeat), ["edges"])
        # Keep each change exactly once. Change only phase or only the MM cache.
        for other in (block(4, edges, caches=(True, False)),
                      block(4, edges, caches=(True, True), phase="repeat")):
            self.assertEqual(v.signatures(4, other), ["edges"])
            with self.assertRaises(ValueError):
                v.signatures(4, repeat[:-1] + other[-1:])

    def test_no_retry_or_network_fallback(self):
        calls = []
        def fail(req, **metadata):
            calls.append(metadata)
            raise TimeoutError("synthetic")
        with self.assertRaises(TimeoutError):
            v.probe(v.Case(4), "fixture", fail, stack="A", caches=(True, False), phase="first")
        self.assertEqual(calls, [{"caches": (True, False), "phase": "first"}])

    def test_incomplete_or_mixed(self):
        rows = block(4, lambda _: "RED,BLUE")
        for bad in (rows[:-1], rows + rows[:1], rows[:-1] + [dict(rows[-1], stack="A")],
                    rows[:-1] + [dict(rows[-1], phase="repeat")],
                    rows[:-1] + [dict(rows[-1], input_sha256=rows[0]["input_sha256"])]):
            with self.assertRaises(ValueError):
                v.signatures(4, bad)
        for args in [(3,), (4, "background"), (4, "5"), (8, "base", "index-0"),
                     (16, "base", "index-17"), (100, "base", "full")]:
            with self.assertRaises(ValueError):
                v.Case(*args)


class FeaturePositions(unittest.TestCase):
    def test_alignment_requires_independent_matching_slices(self):
        for n in v.SIZES:
            case = v.Case(n)
            slots = [dict(png_sha256=h, offset=2+185*i, length=184)
                     for i, h in enumerate(case.image_hashes())]
            items = [dict(slot, aligned_sha256=f"{i:064x}", input_sha256=f"{i:064x}")
                     for i, slot in enumerate(slots)]
            check = v.verify_feature_positions
            self.assertEqual(check(case, slots, items, prompt_tokens=n*185+42), n)
            for bad in (items[:-1], items[::-1], items[:-1] + [dict(items[-1], offset=2)],
                        items[:-1] + [dict(items[-1], input_sha256=items[1]["input_sha256"])]):
                with self.assertRaises(ValueError):
                    check(case, slots, bad, prompt_tokens=n*185+42)
            with self.assertRaises(ValueError):
                check(case, slots, items, prompt_tokens=n*185)


if __name__ == "__main__":
    unittest.main()
