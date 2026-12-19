"""Replay the captured synthetic SSE with the real benchmark reader, without vLLM."""

import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import replay_r43_stepvisible as v


class StepVisible(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT / "reports/r43-stepvisible-20261219.json").read_bytes())
        cls.captures = cls.report["captures"]

    def test_baseline(self):
        self.assertEqual(sha256(v.render(self.report["original"])).hexdigest(), v.ORIGINAL_SHA)
        base = self.captures["base"]["on"]
        self.assertEqual(base["groups"], [1, 2, 3, 4, 5, None, None])
        self.assertEqual(base["reader"]["actions"], [["append", 4], ["set", 4]])
        rows = [json.loads(frame[6:]) for frame in base["frames"][:-1]]
        choices = [row["choices"][0] for row in rows[:-1]]
        self.assertEqual(rows[0]["prompt_token_ids"], [301, 302, 303, 304])
        self.assertEqual(
            [x.get("token_ids") for x in choices], [None, [11, 12], [13], [14, 15, 16], [17]]
        )
        self.assertEqual([x["delta"]["content"] for x in choices], ["", "", " ", "Слово", ""])
        self.assertEqual(rows[-1]["usage"]["completion_tokens"], 7)
        self.assertEqual(base["frames"][-1], "data: [DONE]\n\n")

    def test_replay_each_pair(self):
        self.assertEqual(set(self.captures), set(v.ORIGINAL | v.EXTRA))
        for section, cases in (("original", v.ORIGINAL), ("additional", v.EXTRA)):
            self.assertEqual(set(self.report[section]), set(cases))
            for name, (groups, accepted, total) in cases.items():
                pair = self.captures[name]
                self.assertEqual(pair["on"]["reader"], pair["off"]["reader"])
                for side in ("on", "off"):
                    with self.subTest(case=name, side=side):
                        record = pair[side]
                        actual, reader = v.inspect(
                            record["frames"],
                            record["groups"],
                            groups,
                            side == "on",
                            accepted,
                            total,
                        )
                        self.assertEqual(actual, self.report[section][name][side])
                        self.assertEqual(reader, record["reader"])

    def test_prefill_and_empty_frames(self):
        self.assertEqual(self.captures["no_prefill"]["off"]["groups"][:2], [1, 1])
        mid = self.captures["empty_after_ids"]["on"]
        self.assertEqual(mid["reader"]["actions"], [["append", 5], ["set", 5]])
        empty = json.loads(mid["frames"][2][6:])["choices"][0]
        self.assertEqual(
            (empty["delta"], empty["token_ids"], empty["finish_reason"]),
            ({"content": ""}, [], None),
        )
        stop = json.loads(self.captures["empty_stop"]["on"]["frames"][1][6:])["choices"][0]
        self.assertEqual((stop["delta"], stop["finish_reason"]), ({}, "stop"))
        for case in ("no_text", "empty_stop"):
            entry = self.captures[case]["off"]
            self.assertEqual(entry["reader"]["actions"], [])
            self.assertEqual(entry["reader"]["status"], "no_output")
            self.assertEqual(entry["reader"]["read_through"], len(entry["frames"]))

    def test_whitespace_and_invisible_character(self):
        for case, marks in (
            ("nbsp", [4]),
            ("later_space", [4, 5]),
            ("zero_width", [3, 4]),
            ("zero_width_only", [2]),
        ):
            with self.subTest(case=case):
                entry = self.captures[case]["off"]
                actions = [["append", marks[0]], ["set", marks[0]]]
                actions.extend(["append", i] for i in marks[1:])
                self.assertEqual(entry["reader"]["actions"], actions)
                self.assertEqual(entry["reader"]["status"], "ok")
        only = self.captures["zero_width_only"]["on"]["frames"][1]
        self.assertEqual(json.loads(only[6:])["choices"][0]["delta"], {"content": "\u200b"})

    def test_reasoning_and_failure_after_progress(self):
        trials = self.report["reader_only"]
        self.assertEqual(set(trials), {"reasoning", "alias", "both", "error_after_signal"})
        for name, trial in trials.items():
            with self.subTest(case=name):
                _, result, reader = v.measured_read(trial["frames"])
                self.assertEqual(reader, trial["reader"])
                reasoning = name in ("reasoning", "alias")
                self.assertEqual(
                    reader["first_sse"],
                    {"reasoning": 3, "content": 4} if reasoning else {"content": 4},
                )
                self.assertEqual(reader["reasoning_chunks"], int(reasoning))
                self.assertEqual(reader["content_chunks"], 1)
                self.assertEqual(
                    reader["actions"],
                    [["append", 3], ["set", 3], ["append", 4]]
                    if reasoning
                    else [["append", 4], ["set", 4]],
                )
                if name == "error_after_signal":
                    self.assertEqual((reader["status"], reader["read_through"]), ("api_error", 5))
                    self.assertIsNone(result["done_ns"])
                    self.assertIsNone(result["completion_tokens"])
                else:
                    self.assertEqual(reader["status"], "ok")

    def test_reject_changed_bytes_or_source(self):
        base = self.captures["base"]["on"]
        for ordinal, field, value in [
            (1, "role", "user"),
            (2, "prompt_token_ids", [900]),
            (4, "content", "Иное"),
            (4, "token_ids", [16, 15, 14]),
        ]:
            with self.subTest(field=field):
                frames = base["frames"].copy()
                obj = json.loads(frames[ordinal - 1][6:])
                choice = obj["choices"][0]
                if field == "prompt_token_ids":
                    obj[field] = value
                elif field == "token_ids":
                    choice[field] = value
                else:
                    choice["delta"][field] = value
                frames[ordinal - 1] = "data: " + json.dumps(obj) + "\n\n"
                with self.assertRaises(AssertionError):
                    v.inspect(frames, base["groups"], v.BASE, True, [4], 7)
        with self.assertRaises(AssertionError):
            v.inspect(base["frames"], [1, 1, 2, 3, 4, None, None], v.BASE, True, [4], 7)


if __name__ == "__main__":
    unittest.main()
