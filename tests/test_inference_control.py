"""Deterministic, offline tests of the inference controller and its NIF1 handoff."""
import math
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import inference_control as control
from inference_control import Collector, Decision, Policy, Writer


def update(policy, now, **changes):
    sample = dict(running=0, waiting=0, prefill=False, decoding=False,
                  ttft_ms=None, itl_ms=None, kv_fraction=None)
    sample.update(changes)
    return policy.update(now=now, **sample)


def decode(policy, now, latency=10, **changes):
    return update(policy, now, running=1, decoding=True, itl_ms=latency, payload_ready=True, **changes)


def scrape(*, running=0, waiting=0, swapped=0, prompt=0, generation=0, kv=None,
           ttft=(0, 0), itl=(0, 0)):
    # Tuples are cumulative seconds and count, not per-request milliseconds.
    gauges = dict(num_requests_running=running, num_requests_waiting=waiting,
                  num_requests_swapped=swapped, prompt_tokens_total=prompt,
                  generation_tokens_total=generation,
                  time_to_first_token_seconds_sum=ttft[0], time_to_first_token_seconds_count=ttft[1],
                  inter_token_latency_seconds_sum=itl[0], inter_token_latency_seconds_count=itl[1])
    if kv is not None:
        gauges["kv_cache_usage_perc"] = kv
    return "".join(f'vllm:{key}{{engine="0"}} {value}\n' for key, value in gauges.items())


class PolicyTests(unittest.TestCase):
    def test_bad_limits_and_samples(self):
        for value in (0, -1, math.inf, math.nan):
            for key in ("ttft_ms", "itl_ms"):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    Policy(**{key: value})
        for bad in (dict(running=True), dict(waiting=-1), dict(running=0.1), dict(prefill=0),
                    dict(decoding=1), dict(kv_fraction=1.01), dict(kv_fraction=math.nan),
                    dict(itl_ms=math.inf), dict(ttft_ms=-1), dict(ttft_ms=math.nan)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                update(Policy(), 0, **bad)
        policy = Policy()
        update(policy, 1)
        for time in (-1, .9, math.nan, math.inf):
            with self.subTest(time=time), self.assertRaises(ValueError):
                update(policy, time)

    def test_idle_requires_continuity_then_arrival_immediately_revokes(self):
        for event in (dict(running=1), dict(waiting=1), dict(prefill=True), dict(decoding=True)):
            with self.subTest(event=event):
                p = Policy(itl_ms=20)
                for t in (0, .1, .349):
                    self.assertEqual(update(p, t), Decision(0, False, "idle-check"))
                self.assertEqual(update(p, .35), Decision(1000, False, "idle"))
                self.assertEqual(update(p, .36, **event).permille, 0)
                for t in (.37, .5, .7):
                    self.assertEqual(update(p, t).permille, 0)
                self.assertEqual(update(p, .73).permille, 1000)

    def test_gap_cancels_idle_and_decode_grants(self):
        p = Policy()
        self.assertEqual([update(p, t).permille for t in (0, .2, .4, .8, 1., 1.2)],
                         [0, 0, 1000, 0, 0, 1000])
        p = Policy(itl_ms=20)
        self.assertEqual(decode(p, 0).permille, 0)
        self.assertGreater(decode(p, .2).permille, 0)
        self.assertEqual(decode(p, .6).permille, 0)
        self.assertEqual(decode(p, .7).permille, 0)

    def test_memory_hysteresis_requires_positive_evidence(self):
        p = Policy(itl_ms=20)
        for t, kv in enumerate((.95, .949, None, .87)):
            self.assertEqual(update(p, t / 10, kv_fraction=kv), Decision(0, True, "memory"))
        self.assertEqual(update(p, .4, kv_fraction=.869).permille, 0)
        update(p, .6, kv_fraction=.92)
        self.assertEqual(update(p, .8, kv_fraction=.92), Decision(1000, False, "idle"))
        self.assertEqual(update(p, .81, kv_fraction=1), Decision(0, True, "memory"))

    def test_unknown_headroom_and_long_hold(self):
        for limit, latency in ((None, 5), (10, None), (10, 0)):
            p = Policy(itl_ms=limit)
            for i in range(32):
                decision = decode(p, i / 10, latency)
                self.assertEqual(decision.permille, 0)
            self.assertTrue(decision.release)
        p = Policy(itl_ms=20)
        decode(p, 0)
        self.assertGreater(decode(p, .16).permille, 0)
        self.assertEqual(update(p, .18, running=1, itl_ms=5).permille, 0)

    def test_probe_growth_margin_and_hard_stop(self):
        p = Policy(itl_ms=20)
        self.assertEqual(decode(p, 0).reason, "arrival")
        self.assertEqual(decode(p, .14).permille, 0)
        first = decode(p, .16).permille
        self.assertTrue(0 < first < 1000)
        self.assertEqual(decode(p, .2).permille, first)
        second = decode(p, .31).permille
        self.assertGreater(second, first)
        self.assertEqual(decode(p, .33, 19.5).permille, second // 2)
        self.assertEqual(decode(p, .35, 20), Decision(0, False, "latency"))
        self.assertEqual(decode(p, .55).permille, 0)

    def test_sustained_decode_never_gets_idle_grant(self):
        p = Policy(itl_ms=20)
        rates = [decode(p, i / 5, latency=1).permille for i in range(60)]
        self.assertGreater(max(rates), 0)
        self.assertTrue(all(0 <= rate < 1000 for rate in rates))
        queued = update(p, 12, running=1, decoding=True, itl_ms=1, waiting=1)
        self.assertEqual(queued.permille, 0)
        self.assertEqual(decode(p, 12.05, latency=1).permille, 0)

    def test_bad_probe_backoff_survives_loss_and_later_margin_sample(self):
        for violation, delay in (("ttft", 2), ("latency", 3)):
            with self.subTest(violation=violation):
                p = Policy(itl_ms=20, ttft_ms=100)
                decode(p, 0)
                self.assertGreater(decode(p, .16).permille, 0)
                bad = decode(p, .2, ttft_ms=101) if violation == "ttft" else decode(p, .2, 21)
                self.assertEqual(bad, Decision(0, False, violation))
                p = p.reset_after_error()
                self.assertEqual(decode(p, .4).permille, 0)
                self.assertEqual(decode(p, .6, 19.5).permille, 0)
                for tick in range(8, delay * 10 + 2, 2):
                    self.assertEqual(decode(p, tick / 10).permille, 0)
                self.assertGreater(decode(p, delay + .21).permille, 0)

    def test_prefill_does_not_consume_first_token_violation(self):
        p = Policy(itl_ms=20, ttft_ms=100)
        self.assertEqual(decode(p, 0, ttft_ms=101, prefill=True), Decision(0, False, "ttft"))
        for tick in range(1, 10):
            self.assertEqual(decode(p, tick * .2).permille, 0)
        self.assertGreater(decode(p, 2.01).permille, 0)

    def test_collector_delta_latency_and_token_activity(self):
        p = Policy(ttft_ms=100, itl_ms=20)
        collector = Collector()

        def apply(t, **values):
            return p.update(now=t, payload_ready=True, **vars(collector.observe(scrape(**values))))

        self.assertEqual(apply(0, running=1, itl=(9, 10)).reason, "arrival")
        # New 10ms ITL samples have room despite the high historical mean.
        self.assertGreater(apply(.2, running=1, generation=2, itl=(9.02, 12)).permille, 0)
        late = apply(.25, running=1, generation=3, itl=(9.03, 13), ttft=(.101, 1))
        self.assertEqual(late, Decision(0, False, "ttft"))
        self.assertEqual(apply(.4, running=1, generation=4, itl=(9.04, 14),
                               ttft=(.101, 1)).permille, 0)
        for t, extra in ((.5, dict(swapped=1)), (.6, dict(waiting=1)), (.7, dict(prompt=1))):
            self.assertEqual(apply(t, itl=(9.04, 14), generation=4,
                                   ttft=(.101, 1), **extra).reason, "arrival")


class ControllerTests(unittest.TestCase):
    SLOW = object()
    AT_LIMIT = object()
    BELOW_LIMIT = object()
    INTERRUPT = object()

    def replay(self, documents):
        """Use the real main loop, Collector and Policy with a virtual monotonic clock."""
        pending = iter(documents)
        now = 0.
        actions = []
        handlers = {}

        def read(*args, **kwargs):
            nonlocal now
            item = next(pending)
            if isinstance(item, Exception):
                raise item
            if item in (self.SLOW, self.AT_LIMIT, self.BELOW_LIMIT):
                now += {self.SLOW: .21, self.AT_LIMIT: .2, self.BELOW_LIMIT: .199999999}[item]
                return scrape(generation=100)  # valid counters, age is the sole failure
            if item is self.INTERRUPT:
                handlers[2]()
                return scrape()
            return item

        def sleep(seconds):
            nonlocal now
            now += seconds
            if len(actions) == len(documents) + 1:  # include the writer's startup pause
                handlers[15]()

        clock = SimpleNamespace(perf_counter_ns=lambda: round(now * 1_000_000_000),
                                sleep=sleep, time_ns=lambda: 10**18)
        signals = SimpleNamespace(SIGTERM=15, SIGINT=2, signal=handlers.__setitem__)
        with tempfile.TemporaryDirectory() as work:
            args = ["control", "--state", str(Path(work) / "state"), "--interval-ms", "100"]
            with (patch.object(sys, "argv", args), patch.object(control, "read_metrics", read),
                  patch.object(control, "time", clock), patch.object(control, "signal", signals),
                  patch.object(Writer, "send", lambda writer, decision: actions.append(decision)),
                  patch("builtins.print")):
                control.main()
        self.assertEqual(actions[0], Decision(0, True, "start"))
        self.assertEqual(actions[-1], Decision(0, True, "stop"))
        self.assertEqual(len(actions), len(documents) + 2 - int(documents[-1] is self.INTERRUPT))
        return actions[1:-1]

    def test_stop_during_scrape_does_not_publish_a_late_grant(self):
        result = self.replay([scrape()] * 4 + [self.INTERRUPT])
        self.assertEqual([x.permille for x in result], [0] * 4)

    def test_cli_requires_scrape_strictly_under_200_ms(self):
        before = [scrape(generation=100)] * 5
        self.assertEqual(self.replay(before + [self.BELOW_LIMIT])[-1], Decision(1000, False, "idle"))
        self.assertEqual(self.replay(before + [self.AT_LIMIT])[-1], Decision(0, True, "signal-error"))

    def test_loss_resets_idle_and_collector_before_recovery(self):
        for loss in (OSError("offline"), "not metrics", self.SLOW, scrape(generation=1)):
            with self.subTest(loss=loss):
                before = [scrape(generation=100)] * 5
                # A fresh baseline after failure must not compute a delta from 100.
                result = self.replay(before + [loss] + [scrape()] * 5)
                self.assertEqual([x.permille for x in result], [0] * 4 + [1000, 0] + [0] * 4 + [1000])
                self.assertEqual(result[5], Decision(0, True, "signal-error"))
                self.assertNotIn("signal-error", [x.reason for x in result[6:]])

    def test_lost_kv_gauge_cannot_clear_pressure(self):
        # Disappearance and return of KV change the Collector's schema.
        result = self.replay([scrape(kv=.96)] + [scrape()] * 7 +
                             [scrape(kv=.90)] * 3 + [scrape(kv=.86)] * 5)
        self.assertTrue(all(x.permille == 0 and x.release for x in result[:11]))
        self.assertEqual(result[-1], Decision(1000, False, "idle"))


class WriterTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"

    def frame(self, duty, release):
        raw = self.path.read_bytes()
        self.assertRegex(raw, rb"\ANIF1 [1-9]\d* [1-9]\d* \d+ [01]\n\Z")
        self.assertLess(len(raw), 100)
        _, seq, value, flag = map(int, raw.split()[1:])
        self.assertEqual((value, flag), (duty, release))
        return seq

    def test_one_writer_reentry_exit_and_restart(self):
        writer = Writer(self.path)
        with self.assertRaisesRegex(RuntimeError, "test interruption"):
            with writer.owned():
                seq = self.frame(0, 1)
                writer.send(Decision(420, False, "decode"))
                self.assertGreater(self.frame(420, 0), seq)
                active = self.path.read_bytes()
                for other in (writer, Writer(self.path)):
                    with self.assertRaises((OSError, ValueError, RuntimeError)), other.owned():
                        self.fail("concurrent state writer admitted")
                    self.assertEqual(self.path.read_bytes(), active)
                raise RuntimeError("test interruption")
        stopped = self.frame(0, 1)
        with writer.owned():
            self.assertGreater(self.frame(0, 1), stopped)
        with Writer(self.path).owned() as replacement:
            self.frame(0, 1)
            replacement.send(Decision(1000, False, "idle"))
            self.frame(1000, 0)
        self.frame(0, 1)

    def test_failed_replace_preserves_previous_pause_without_temp_files(self):
        with Writer(self.path).owned() as writer:
            old = self.path.read_bytes()
            with patch.object(control.os, "replace", side_effect=PermissionError), self.assertRaises(OSError):
                writer.send(Decision(1000, False, "idle"))
            self.assertEqual(self.path.read_bytes(), old)
            self.assertFalse(list(self.path.parent.glob(".nif-*")))

    def test_send_requires_ownership_and_valid_grant(self):
        writer = Writer(self.path)
        grant = Decision(1000, False, "idle")
        with self.assertRaises(RuntimeError):
            writer.send(grant)
        self.assertFalse(self.path.exists())
        with writer.owned():
            old = self.path.read_bytes()
            with self.assertRaises(RuntimeError):
                Writer(self.path).send(grant)
            for value, release in ((True, False), (10.5, False), (1, True), (1001, False), (0, 1)):
                with self.subTest(value=value, release=release), self.assertRaises(ValueError):
                    writer.send(Decision(value, release, "invalid"))
            self.assertEqual(old, self.path.read_bytes())
        with self.assertRaises(RuntimeError):
            writer.send(grant)
        self.frame(0, 1)

    def test_never_replace_foreign_or_invalid_protocol_data(self):
        for data in (b"", b"foreign\n", b"a" * 100, b"NIF1 1 1 1001 0\n", b"NIF1 1 1 0 2\n",
                     b"NIF1 1 1 20 1\n", b"NIF1 1 1 0 1", b"NIF1 1 1 0 1\r\n",
                     b"NIF1 1 0 0 1\n", b"NIF1 1 9223372036854775808 0 1\n"):
            with self.subTest(data=data):
                self.path.write_bytes(data)
                with self.assertRaises(ValueError), Writer(self.path).owned():
                    self.fail("invalid frame replaced")
                self.assertEqual(self.path.read_bytes(), data)

    @unittest.skipIf(os.name == "nt", "creating symlinks may require Windows privileges")
    def test_refuse_symlink_state_and_lock(self):
        target = self.path.with_name("original")
        target.write_bytes(b"NIF1 1 1 0 1\n")
        for path in (self.path, self.path.with_suffix(".lock")):
            path.symlink_to(target)
            with self.assertRaises(ValueError), Writer(self.path).owned():
                self.fail("symlink accepted")
            self.assertTrue(path.is_symlink())
            self.assertEqual(target.read_bytes(), b"NIF1 1 1 0 1\n")
            path.unlink()


if __name__ == "__main__":
    unittest.main()
