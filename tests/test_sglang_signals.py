"""Local SGLang exposition fixtures only. No sockets or accelerator access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from sglang_signals import Collector
from vllm_signals import Snapshot


def engine(*, tp=0, dp=0, pp=0, ep=0, running=0, queue=0, grammar=0, kv=.25,
           prefill=100, decode=300):
    labels = (f'engine_type="unified",model_name="test",moe_ep_rank="{ep}",'
              f'pp_rank="{pp}",tp_rank="{tp}",dp_rank="{dp}"')
    return (
        f'sglang:num_running_reqs{{{labels}}} {running}\n'
        f'sglang:num_queue_reqs{{{labels}}} {queue}\n'
        f'sglang:num_grammar_queue_reqs{{{labels}}} {grammar}\n'
        f'sglang:token_usage{{{labels}}} {kv}\n'
        f'sglang:realtime_tokens_total{{{labels},mode="prefill_compute"}} {prefill}\n'
        f'sglang:realtime_tokens_total{{mode="decode",{labels}}} {decode}\n'
    )


def http(method, endpoint, value):
    return f'sglang:http_requests_active{{method="{method}",endpoint="{endpoint}"}} {value}\n'


class SignalTests(unittest.TestCase):
    def test_idle_ignores_health_and_monitor_requests(self):
        collector = Collector()
        text = (engine() + http("GET", "/metrics", 1) + http("GET", "/health", 3)
                + '# HELP sglang:num_running_reqs Requests\n'
                + 'sglang:realtime_tokens_total{mode="prefill_cache"} 5000\n'
                + 'process_cpu_seconds_total 12.5\n')
        self.assertEqual(collector.observe(text), Snapshot(0, 0, .25, None, None, False, False))
        self.assertEqual(collector.observe(engine()), Snapshot(0, 0, .25, None, None, False, False))

    def test_post_precedes_scheduler_and_is_not_counted_twice(self):
        collector = Collector()
        collector.observe(engine())
        active = http("POST", "/v1/chat/completions", 1) + http("GET", "/health", 10)
        self.assertEqual(collector.observe(engine() + active).running, 1)
        self.assertEqual(collector.observe(engine(running=1) + active).running, 1)
        self.assertEqual(collector.observe(engine() + active + http("POST", "/generate", 2)).running, 3)
        self.assertEqual(collector.observe(engine() + http("POST", "/generate", 0)).running, 0)

    def test_queue_and_grammar(self):
        self.assertEqual(Collector().observe(engine(queue=1, grammar=2)).waiting, 3)
        self.assertEqual(Collector().observe(engine(grammar=1)).waiting, 1)

    def test_no_latency_inferred_from_decode(self):
        collector = Collector()
        collector.observe(engine())
        self.assertEqual(collector.observe(engine(prefill=101)),
                         Snapshot(0, 0, .25, None, None, True, False))
        self.assertEqual(collector.observe(engine(prefill=101, decode=999, running=1)),
                         Snapshot(1, 0, .25, None, None, False, True))
        self.assertEqual(collector.observe(engine(prefill=101, decode=999)),
                         Snapshot(0, 0, .25, None, None, False, False))

    def test_multiple_ranks_and_logical_engines(self):
        collector = Collector()
        replica = engine(tp=1, pp=1, ep=1, kv=.95, running=2, grammar=1)
        other = engine(dp=1, kv=.5, running=1, queue=1)
        base = engine(running=2, grammar=1)
        self.assertEqual(collector.observe(base + replica + other),
                         Snapshot(3, 2, .95, None, None, False, False))
        updated = engine(tp=1, pp=1, ep=1, kv=1, prefill=110, decode=301)
        self.assertEqual(collector.observe(other + updated + base),
                         Snapshot(3, 2, 1, None, None, True, True))

    def test_reset_on_one_rank_is_not_hidden_by_growth_on_another(self):
        collector = Collector()
        collector.observe(engine() + engine(tp=1))
        reset = engine(decode=1) + engine(tp=1, decode=2000)
        with self.assertRaises(ValueError):
            collector.observe(reset)
        self.assertFalse(collector.observe(reset).decoding)
        with self.assertRaises(ValueError):
            collector.observe(engine())
        self.assertFalse(collector.observe(engine()).prefill)

    def test_start_time_change(self):
        collector = Collector()
        collector.observe("process_start_time_seconds 1\n" + engine())
        with self.assertRaises(ValueError):
            collector.observe("process_start_time_seconds 2\n" + engine(prefill=200))

    def test_missing_duplicate_and_bad_series_do_not_report_idle(self):
        good = engine()
        for bad in [
            "", "<html>", "# HELP something\n", "other 0\n", http("GET", "/metrics", 1),
            good.replace("num_running_reqs", "unknown"), good.replace('mode="decode"', 'mode="unknown"'),
            good.replace("num_queue_reqs", "unknown"), good.replace("tp_rank", "unexpected", 1),
            good + good, good + 'sglang:realtime_tokens_total 0\n',
            good + 'sglang:http_requests_active{endpoint="/metrics"} 0\n',
            good + http("POST", "/generate", -1), good + http("GET", "/", 1) * 2,
            engine(running="NaN"), engine(kv="Inf"), engine(kv=1.1), engine(decode=1.5),
            engine(prefill=-1), engine(queue=1.5), engine(grammar=-1),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Collector().observe(bad)

    def test_bad_scrape_does_not_replace_baseline(self):
        collector = Collector()
        collector.observe(engine())
        with self.assertRaises(ValueError):
            collector.observe(engine(prefill=300, grammar="NaN"))
        self.assertTrue(collector.observe(engine(prefill=120)).prefill)


if __name__ == "__main__":
    unittest.main()
