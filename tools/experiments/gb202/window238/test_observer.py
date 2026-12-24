# SPDX-License-Identifier: MIT
"""Only synthetic sources are executed. No operator files are required."""

from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import observer as obs


def schedule(**changes):
    values = dict(total_s=95000, lease_s=90001, drain_s=85000, report_s=92000,
                  observe_s=94000, calendar_s=95010, prepare_s=69)
    return SimpleNamespace(**{**values, **changes})


# Tiny stand-ins allow exercising the transformations without importing a kit.
SAMPLE = {
    obs._CONTROL: """
NS = 10**9
AGE_LIMIT_S = {'checked': 100, 'stage': 25}
PREPARATION_US = 105_000_000
def check(age, step, lease, idle, history, elapsed, preparation_us):
    return (age < AGE_LIMIT_S[step] * NS, lease[1] - lease[0] <= 125_000_000_000,
            idle < lease[0] + 55 * NS, history['max_drain_gap']<55*NS,
            elapsed<300*NS, elapsed<265*NS, preparation_us + 310_000_000)
""",
    obs._STEPS: """
def observe(stamp, g, poll):
    limit=stamp+290*10**9
    while g['bt']()<limit:
        if not poll.poll(max(0,(limit-g['bt']()+999999)//1000000)):break
        return True
    return False
""",
    obs._READBACK: r"""
import re
def parse(x):
    m = re.fullmatch(r'(?:([12])m)?(?:([1-9]|[1-5][0-9])s)?(?:([1-9][0-9]{0,2})ms)?', x)
    if not m or not x:
        raise ValueError()
    minutes, seconds, ms = map(int, m.groups("0"))
    return (minutes * 60 + seconds) * 1000 + ms
def accepts(raw, min_remaining_ms):
    m = re.fullmatch(rf'(a)([1-9][0-9]{{0,5}})ms', raw)
    return bool(m and int(m[2]) <= 125000 and min_remaining_ms <= 125000)
element = r'timeout ([0-9ms]+) expires ([0-9ms]+)'
""",
    obs._REPLY: """
NS = 10**9
MAX = 125 * NS
def notice(seconds):
    if not 1 <= seconds <= 125:
        raise ValueError()
    return seconds
""",
}


def pinned(files):
    return {k: (sha256(v.encode()).hexdigest(),) for k, v in files.items()}


def model(**changes):
    with patch.object(obs, "_SOURCES", pinned(SAMPLE)):
        result = obs.adapt(SAMPLE, schedule(**changes))
    namespaces = {}
    for key, text in result.items():
        exec(text, namespaces.setdefault(key, {}))
    return namespaces


class Observer(unittest.TestCase):
    def test_hashes_and_unique_replacements(self):
        with self.assertRaises(ValueError):
            obs.adapt(SAMPLE, schedule())
        with patch.object(obs, "_SOURCES", pinned(SAMPLE)):
            for name in SAMPLE:
                for value in (None, SAMPLE[name].encode(), SAMPLE[name] + "# drift"):
                    with self.subTest(key=name), self.assertRaises(ValueError):
                        obs.adapt({**SAMPLE, name: value}, schedule())
            source = {**SAMPLE, "extra": "keep"}
            output = obs.adapt(source, schedule())
            self.assertEqual(source, {**SAMPLE, "extra": "keep"})
            self.assertEqual(output["extra"], "keep")
            with self.assertRaises(ValueError):
                obs.adapt(output, schedule())
        for replacement in ("", SAMPLE[obs._REPLY] * 2):
            bad = {**SAMPLE, obs._REPLY: replacement}
            with patch.object(obs, "_SOURCES", pinned(bad)), self.assertRaises(ValueError):
                obs.adapt(bad, schedule())

    def test_exact_time_and_calendar(self):
        c = model()[obs._CONTROL]
        self.assertEqual(c["PREPARATION_US"], 69_000_000)
        n = 10**9
        args = (69*n, "checked", (1, 90001*n+1), 85000*n+1,
                {"max_drain_gap": 85000*n}, 92000*n, c["PREPARATION_US"])
        self.assertEqual(c["check"](*args), (False, True, False, False, True, False, 95079_000_000))
        self.assertFalse(c["check"](25*n, "stage", *args[2:])[0])
        self.assertFalse(c["check"](1, "checked", (0, 90001*n+1), *args[3:])[1])
        self.assertFalse(c["check"](*args[:5], 95000*n, 0)[4])
        c = model(report_s=300)[obs._CONTROL]
        self.assertEqual(c["check"](*args[:5], 300*n, 0)[4:6], (True, False))

    def test_duration_and_notice(self):
        tables = model()
        r = tables[obs._READBACK]
        for text, ms in (("3m", 180000), ("16m40s", 1000000), ("1d1h1s", 90001000),
                         ("11h2m3s4ms", 39723004), ("9ms", 9)):
            self.assertEqual(r["parse"](text), ms)
        for text in ("", "0s", "60m", "24h", "01d", "1m1h", "2ms1s", "5m4m"):
            with self.assertRaises(ValueError):
                r["parse"](text)
        self.assertRegex("timeout 1d1h1s expires 20h", r["element"])
        self.assertTrue(r["accepts"]("a90001000ms", 90001000))
        self.assertFalse(r["accepts"]("a90001001ms", 1))
        self.assertFalse(r["accepts"]("a90001000ms", 90001001))
        reply = tables[obs._REPLY]
        self.assertEqual(reply["MAX"], 90001 * 10**9)
        self.assertEqual(reply["notice"](90001), 90001)
        for invalid in (0, 90002):
            with self.assertRaises(ValueError):
                reply["notice"](invalid)

    def test_poll_remainder(self):
        duration = 3_000_000
        steps = model(total_s=duration+5, observe_s=duration, calendar_s=duration+10)[obs._STEPS]
        waits = []
        def poll(ms):
            waits.append(ms)
            return []
        self.assertFalse(steps["observe"](1, {"bt": lambda: 1 + sum(waits)*10**6},
                                         SimpleNamespace(poll=poll)))
        self.assertEqual(waits, [2147483647, 852516353])

    def test_invalid_schedule(self):
        with patch.object(obs, "_SOURCES", pinned(SAMPLE)):
            for field in vars(schedule()):
                for v in (0, -1, True, 1.5, None):
                    with self.subTest(field=field, v=v), self.assertRaises(ValueError):
                        obs.adapt(SAMPLE, schedule(**{field: v}))
            for changes in (dict(total_s=1), dict(drain_s=90001),
                            dict(calendar_s=94000), dict(report_s=94000)):
                with self.assertRaises(ValueError):
                    obs.adapt(SAMPLE, schedule(**changes))


if __name__ == "__main__":
    unittest.main()
