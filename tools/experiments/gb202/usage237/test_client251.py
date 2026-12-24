# SPDX-License-Identifier: MIT
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import client251
from counter_points import counter_points
from progress import milestones
from usage import summarize

ROOT = os.environ.get("CLEAR247_SCALE")
RID = "1" * 32
IDENTITY = "chatcmpl-" + RID


class Points(unittest.TestCase):
    def test_bad_rows(self):
        for rows in ([], [[0, 1]], [[2, 1], [1, 2]], [[1, True]], [[False, 1]],
                     [[1, 3], [2, None], [3, 1]], [[1, -1]], [[5, 1]], [[1, 5]],
                     [(1, 0)], [[1, 1.0]]):
            with self.assertRaises(ValueError):
                counter_points(rows, 1, 4, 4)

    def test_boundaries(self):
        rows = [[1, 0], [1, 2], [1, 4], [4, 4]]
        self.assertEqual(counter_points(rows, 1, 4, 4), ("continuous", 0, [(0, 2), (0, 4)]))
        self.assertEqual(counter_points(rows[:2], 1, 4, 4), ("partial", 0, None))
        self.assertEqual(counter_points([[2, None]], 1, 4, 4), ("final_only", 1, None))
        for args in ((1, 1, 1), (-1, 4, 1), (0, False, 4), (0, 4, True)):
            with self.assertRaises(ValueError):
                counter_points(rows, *args)

    def test_refuse_arbitrary_code(self):
        with self.assertRaises(ValueError):
            client251.adapt(b"")


def events(counts):
    def encode(choices, count):
        obj = dict(id=IDENTITY, choices=choices)
        if count is not None:
            obj["usage"] = dict(prompt_tokens=371, completion_tokens=count, total_tokens=371 + count)
        return json.dumps(obj).encode()

    rows = []
    for i, count in enumerate(counts):
        choice = dict(index=0, delta=dict(content="x" if i else ""),
                      finish_reason="length" if i == len(counts)-1 else None)
        rows.append(encode([choice], count))
    return rows + [encode([], 192), b"[DONE]"]


@unittest.skipUnless(ROOT, "requires authenticated client archives")
class Client(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def read(name):
            return (Path(ROOT) / name / "release/client.py").read_bytes()
        src = client251.adapt(read("b48"))
        if client251.adapt(read("a42")) != src:
            raise ValueError("paired client differs")
        cls.client = {}
        exec(compile(src, "<local-client>", "exec"), cls.client)

    def test_wire(self):
        client = self.client.copy()
        serialize = lambda obj: json.dumps(obj, sort_keys=True).encode()
        payload = dict(max_tokens=192)
        # Only the synthetic input digest is different from the sealed profile.
        src = client251.adapt((Path(ROOT) / "b48/release/client.py").read_bytes())
        exec(compile(src, "<local-client>", "exec"), client)
        client["INPUT_SHA256"] = sha256(serialize(payload)).hexdigest()
        body = client["prepare_body"](payload, serialize)
        obj = json.loads(client["bind_body"](body, RID))
        self.assertEqual(obj["request_id"], RID)
        self.assertEqual(obj["stream_options"], dict(include_usage=True, continuous_usage_stats=True))
        del obj["request_id"]
        obj["stream_options"]["continuous_usage_stats"] = False
        with self.assertRaises(client["ExchangeError"]):
            client["bind_body"](json.dumps(obj).encode(), RID)

    def read(self, raw, size=1, correct=True):
        self.client["CONTENT_SHA256"] = sha256(b"x" * (len(raw)-3)).hexdigest() if correct else "0"*64
        body = b"".join(b"data: " + data + b"\r\n\r\n" for data in raw)
        blocks = (body[i:i+size] for i in range(0, len(body), size))
        result = dict(chunk_ns=[])
        extra = self.client["_stream"](blocks, iter(range(10, 1000)).__next__, result, 192, RID)
        return extra, result

    def test_accounting(self):
        for counts in ([0, 6, 6, 192], [None, None, None], [0, None, 192], [0, 1, 188]):
            raw = events(counts)
            expected = summarize(list(zip(raw, range(10, 1000))), 5, IDENTITY)
            for size in (1, 37, 65536):
                extra, result = self.read(raw, size)
                mode, missing, points = counter_points(extra["usage_samples"], 5, result["done_ns"], 192)
                self.assertEqual((mode, missing), (expected["counter_mode"], expected["missing_usage"]))
                self.assertEqual(points, milestones(expected))
                self.assertEqual(result["usage_ns"], 10+len(counts))
                self.assertEqual(result["chunks"], len(counts)-1)
                self.assertEqual(result["completion_tokens"], 192)

    def test_reject(self):
        raw = events([0, 6, 192])
        for bad in (events([0, 9, None, 6]), events([0, True, 192]), events([-1, 192]),
                    events([193, 192]), raw[:-1], raw[:-2]+raw[-1:], raw + raw[-1:],
                    raw[:-1]+raw[-2:], [raw[0].replace(RID.encode(), b"fake"), *raw[1:]],
                    [raw[0].replace(b'"total_tokens": 371', b'"total_tokens": 372'), *raw[1:]]):
            with self.assertRaises(self.client["ExchangeError"]):
                self.read(bad)
        with self.assertRaises(self.client["ExchangeError"]):
            self.read(raw, correct=False)

    def test_closed_route_counter_shape_only(self):
        # Replay the counts only. There are no original SSE frames or timestamps here.
        actual = json.loads((Path(ROOT) / "usage237/stream.json").read_bytes())["summary"]
        counts = [0]
        for n in actual["token_increments"]:
            counts.append(counts[-1]+n)
        self.assertEqual(len(counts), actual["choice_events"])
        extra, result = self.read(events(counts))
        mode, _, points = counter_points(extra["usage_samples"], 5, result["done_ns"], 192)
        self.assertEqual(mode, "continuous")
        self.assertEqual(len(points), len(actual["token_increments"]))
        self.assertEqual(points[-1][1], 192)
