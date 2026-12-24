# SPDX-License-Identifier: MIT
import asyncio
import hashlib
import importlib.util
from itertools import accumulate, product
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from prefix378 import prefix_ranges
import stage359


class Prefix(unittest.TestCase):
    def test_equal_totals(self):
        self.assertEqual(prefix_ranges([2, 0, 0, 3], [0, 2, 2, 5]),
                         [(0, 0), (1, 3), (1, 3), (4, 4)])
        self.assertEqual(prefix_ranges([0, 2], [0]), [(0, 1)])
        self.assertEqual(prefix_ranges([0, 0], [0], final_usage=0, done=True), [(0, 2)])

    def test_whole_outputs_only(self):
        self.assertIsNone(prefix_ranges([2, 3], [4]))
        self.assertIsNone(prefix_ranges([5], [2, 5]))
        self.assertEqual(prefix_ranges([2, 3], [0, 5]), [(0, 0), (2, 2)])
        self.assertEqual(prefix_ranges([2, 3], [2], final_usage=5, done=True), [(1, 1)])

    def test_invalid_or_incomplete(self):
        for ledger in (None, [], [-1], [True], [1.0], [None]):
            self.assertIsNone(prefix_ranges(ledger, [0]))
        for samples in (None, [], [2, 1], [False], [2.0], [None], [3], [-1]):
            self.assertIsNone(prefix_ranges([1, 1], samples))
        for final in (None, True, 1.0, 2):
            self.assertIsNone(prefix_ranges([1], [1], final_usage=final, done=True))
        self.assertIsNone(prefix_ranges([1], [1], final_usage=0))

    def test_exhaustive_small_ledgers(self):
        for width in range(1, 6):
            for sizes in product(range(3), repeat=width):
                totals = list(accumulate(sizes, initial=0))
                for count in range(sum(sizes) + 2):
                    matches = [i for i, t in enumerate(totals) if t == count]
                    expected = [(matches[0], matches[-1])] if matches else None
                    self.assertEqual(prefix_ranges(sizes, [count]), expected)

    @unittest.skipUnless(os.getenv("NEURO_R43_STREAM_ROOT"), "supply STEPSTREAM1 snapshots")
    def test_generator_suppressed_deltas(self):
        sys.path.insert(0, str(HERE.parents[3]))
        from tools import replay_r43_stepstream as replay
        s = replay.snapshot(Path(os.environ["NEURO_R43_STREAM_ROOT"]))
        # Extend only the fixture's missing protocol fields and parser.
        class Delta(s.DeltaMessage):
            tool_calls: list | None = None

        s.DeltaMessage = Delta
        s.as_list = list

        async def run(hide_first):
            sizes = []

            class Parser:
                def parse_delta(self, delta_text, delta_token_ids, finished, **kwargs):
                    sizes.append(len(delta_token_ids))
                    if finished or (not hide_first and delta_text):
                        return Delta(content=delta_text)

            case = s.Case(s, True, "continuous", "none")
            case.parser_cls = Parser
            case._make_parser = lambda *args: Parser()
            s.create_error_response = case.error_factory
            s.build_spec_decoding_metrics = case.build

            async def packets():
                async for packet in case.packets():
                    yield packet
                    if packet.outputs[0].finish_reason is None:
                        packet.outputs[0].text = ""
                        packet.outputs[0].token_ids = []
                        yield packet
                        yield packet

            args = list(case.args)
            args[1], args[5] = packets(), object()
            frames = [f async for f in case.chat_completion_stream_generator(*args)]
            self.assertEqual(frames.pop().strip(), "data: [DONE]")
            rows = [json.loads(f.removeprefix("data: ")) for f in frames]
            final = rows.pop()
            self.assertEqual(final["choices"], [])
            self.assertEqual(sizes, [2, 0, 0, 3])
            counts = [r["usage"]["completion_tokens"] for r in rows]
            self.assertEqual(counts, [0, 5] if hide_first else [0, 2, 5])
            return prefix_ranges(sizes, counts, final_usage=final["usage"]["completion_tokens"],
                                 done=True)

        self.assertEqual(asyncio.run(run(False)), [(0, 0), (1, 3), (4, 4)])
        self.assertEqual(asyncio.run(run(True)), [(0, 0), (4, 4)])

    @unittest.skipUnless(os.getenv("NEURO_CLIENT_DIR"), "supply pinned synthetic client")
    def test_same_first_content_different_tap(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kit"
            stage359.prepare(Path(os.environ["NEURO_CLIENT_DIR"]), out)
            spec = importlib.util.spec_from_file_location("fixture378", out / "client.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod.CONTENT_SHA256 = hashlib.sha256(b"hello").hexdigest()

            def sse(delta, count, finish=None):
                choices = [] if delta is None else [dict(index=0, delta=delta, finish_reason=finish)]
                usage = dict(prompt_tokens=371, completion_tokens=count, total_tokens=371+count)
                row = dict(id="chatcmpl-fixture", choices=choices, usage=usage)
                return b"data: " + json.dumps(row).encode() + b"\n\n"

            for terminal in (True, False):
                blocks = [sse({"role": "assistant"}, 0), sse({"reasoning": "x"}, 2),
                          sse({"content": "hello"}, 5, "length" if terminal else None)]
                if not terminal:
                    blocks.append(sse({}, 5, "length"))
                blocks.extend([sse(None, 5), b"data: [DONE]\n\n"])
                result, frames = dict(chunk_ns=[]), []
                extra = mod._stream(iter(blocks), iter(range(20, 50)).__next__, result, 5,
                                    "fixture", lambda *args: frames.append(args))
                self.assertEqual(extra["usage_samples"][:3], [[20, 0], [21, 2], [22, 5]])
                self.assertEqual(result["reasoning_first_ns"], 21)
                self.assertEqual(result["content_first_ns"], 22)
                self.assertEqual(frames, [(b"Z", 22)] if terminal else [(b"T", 22, 5), (b"Z", 23)])
                self.assertLess(frames[-1][1], result["done_ns"])


if __name__ == "__main__":
    unittest.main()
