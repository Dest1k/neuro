# SPDX-License-Identifier: MIT
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prep126


class Preparation(unittest.TestCase):
    def test_only_timeout_has_another_sample(self):
        for misses in range(3):
            sample = ({"at": 100}, 95, 105)
            read = Mock(side_effect=[TimeoutError()] * misses + [sample])
            sleep = Mock()
            self.assertEqual(prep126.stage_sample(read, sleep, lambda: 5), (sample, misses+1))
            self.assertEqual(sleep.call_count, misses)
            self.assertEqual(read.call_count, misses+1)
        for error, attempts in [(TimeoutError, 3), (ConnectionResetError, 1),
                                (ValueError, 1), (PermissionError, 1)]:
            read = Mock(side_effect=error("sensitive content"))
            pause = Mock()
            sample, why = prep126.stage_sample(read, pause, Mock(side_effect=[90, 110]))
            self.assertIsNone(sample)
            self.assertEqual(why, dict(staged=False, read_error=error.__name__,
                                       attempts=attempts, elapsed_ns=20))
            self.assertEqual(read.call_count, attempts)
            self.assertEqual(pause.call_count, attempts-1)

    def test_no_write_on_failure_or_second_write_on_recovery(self):
        stage = """r,lo,hi=read3(expect['PROXY'],expect['APPGEN'])
base.mkdir(mode=0o700)
result=dict(staged=True,identity=[1,1])
"""
        code = prep126.transform({"release/stage.inc": stage.encode(),
                                  "controller.py": b"    accepted=stage['staged']"})["release/stage.inc"]
        for error in (TimeoutError, ValueError):
            ns = dict(read3=Mock(side_effect=error), expect=dict(PROXY=2, APPGEN="f"*32),
                      base=Mock(), _g3clock=lambda: 1, _time3=Mock(), json=json)
            with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
                exec(code, ns)
            ns["base"].mkdir.assert_not_called()
            self.assertEqual(json.loads(out.getvalue())["read_error"], error.__name__)
        ns["read3"] = Mock(side_effect=[TimeoutError, ({"at": 5}, 3, 10)])
        exec(code, ns)
        ns["base"].mkdir.assert_called_once_with(mode=0o700)
        self.assertEqual(ns["result"]["attempts"], 2)

    def test_only_an_adjacent_confirmed_non_window(self):
        last, source = Path("a02"), Path("b01")
        close = dict(operation="x", leg="A", no_window=True, no_hold=True, delivery=0,
                     model_requests=0, delivery_unknown=False, hardware_trial=False)
        data = {
            "closed.json": dict(close, proof="no-window.json", previous="issued.json"),
            "issued.json": dict(operation="x", binding="binding.json", previous="worker-closed.json"),
            "no-window.json": dict(close, prior_window="b01", return_ok=True, success=False),
            "binding.json": dict(operation="x", leg="A", pair_ref="b01", pair_proof="success-evidence.json")
        }
        def select(previous, records):
            return prep126.measurement_source(previous, source, "A",
                                               lambda path: records[path.name], lambda path: path.name)
        self.assertEqual(select(source, {}), source)
        self.assertEqual(select(last, data), source)
        for name, updates in (
            ("no-window.json", dict(prior_window="b03", no_window=False, success=True,
                                    return_ok=False, delivery_unknown=True, model_requests=1)),
            ("closed.json", dict(hardware_trial=True, delivery=1, no_hold=False, proof="stale")),
            ("issued.json", dict(binding="stale", previous="other-window")),
            ("binding.json", dict(pair_proof="wrong", pair_ref="b00", operation="x2", leg="B"))
        ):
            for key, value in updates.items():
                with self.subTest(field=key), self.assertRaises(ValueError):
                    select(last, {**data, name: {**data[name], key: value}})


if __name__ == "__main__":
    unittest.main()
