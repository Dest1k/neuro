# SPDX-License-Identifier: MIT
"""Reproduce the demand boundary in the REOPEN517 isolated fixture."""
import hashlib
from pathlib import Path
from unittest.mock import Mock, patch
import os
import runpy
import unittest


def scenario(suite, busy_seconds):
    case = suite["Reopen517Test"]("test_normal_yield_completes_before_opened")
    case.setUp()
    stock = case.stock_fn
    calls, times, issued, posts = [], [], [], []

    def observe(site, op):
        now = case.release_hold_fn.__globals__["clock"]() - 1000
        state = site.h.ac.status()
        state.update(active=["new"] if now < busy_seconds else [], queued=[])
        # Give the miner an immediate start when demand ends. Even this
        # optimistic service cannot meet a shorter observation budget.
        state["miner_running"] = now >= busy_seconds
        case.assertFalse(any(state[k] for k in ("benchmark_hold", "model_hold", "miner_error")))
        times.append(now)
        return stock(site, op)

    class Log(suite["Log"]):
        def __init__(self, op, owner, on_removed):
            op["deadline"] = 1120
            super().__init__(op, owner, on_removed)
            issued.append(self)

        def once(self, key, value):
            calls.append(key)
            super().once(key, value)

    reopen = case.reopen_fn

    def track(access, op, owner):
        client = access.h.ac.cli
        with patch.object(client, "call", wraps=client.call) as post:
            try:
                return reopen(access, op, owner)
            finally:
                posts.extend(c.args[:2] for c in post.call_args_list)

    # The fixture injects the simulated clock and services through each
    # method's globals. Keep that namespace local to the original method.
    case.stock_fn = Mock(side_effect=observe)
    case.stock_fn.__globals__ = stock.__globals__
    case.reopen_fn = Mock(side_effect=track)
    case.reopen_fn.__globals__ = reopen.__globals__
    try:
        with patch.dict(case.harness.__func__.__globals__, {"Log": Log}):
            ok, _, _ = case.harness()
    except suite["Refused"] as exc:
        if str(exc) != "HOLD release unresolved":
            raise
        ok = False
    log, = issued
    case.assertEqual(posts, [("POST", "/unhold-miner")])
    case.assertEqual(calls, ["removed", "unhold-intent", "unheld"])
    case.assertTrue(log.has("removed") and log.has("unheld"))
    return ok, times


@unittest.skipUnless(os.environ.get("NEURO_REOPEN517_SOURCE") and
                     os.environ.get("NEURO_REOPEN517_FIXTURE"), "requires isolated REOPEN517 copies")
class TestDemandWindow(unittest.TestCase):
    def test_candidate_516_boundary(self):
        fixture = Path(os.environ["NEURO_REOPEN517_FIXTURE"])
        self.assertEqual(hashlib.sha256(fixture.read_bytes()).hexdigest(),
                         "f732cbe7b0e9e993bca905ebd19a802b9bae1208003fab6e00ee14d2bdf6c456")
        suite = runpy.run_path(str(fixture))
        ok, times = scenario(suite, 5)
        self.assertTrue(ok)
        self.assertEqual(times[-2:], [5, 5])
        ok, times = scenario(suite, 35)
        self.assertFalse(ok)
        self.assertEqual(times, [i / 2 for i in range(60)])


if __name__ == "__main__":
    unittest.main()
