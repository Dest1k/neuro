"""Synthetic one-request payloads only."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from spec_decode_usage import inspect_capture


def example():
    return dict(id="synthetic", choices=[], usage=dict(completion_tokens=4), metrics=dict(
        speculative_decoding=dict(num_spec_tokens=5, num_spec_steps=2,
                                  acceptance_histogram=[1, 0, 1, 0, 0, 0],
                                  num_accepted_draft_tokens=2, num_draft_tokens=7,
                                  mean_acceptance_length=2.0, draft_acceptance_rate=2/7,
                                  per_step_accepted=[2, 0], per_step_drafted=[5, 2])))


def encode(row):
    return json.dumps(row).encode()


def frame(row):
    return b"data: " + encode(row) + b"\r\n\r\n"


FINISH = frame(dict(id="synthetic", choices=[
    dict(index=0, finish_reason="length", delta=dict(content="input-do-not-print"))]))
DONE = b"data: [DONE]\n\n"


def read(body):
    return inspect_capture(body, stream=True, http_status=200)


class SpecDecodeUsageTests(unittest.TestCase):
    def test_standalone_isolated_cli(self):
        script = Path(__file__).resolve().parents[1] / "tools/spec_decode_usage.py"
        body = FINISH + frame(example()) + DONE
        proc = subprocess.run([sys.executable, "-IB", str(script), "--format", "sse",
                               "--http-status", "200"], input=body, capture_output=True,
                              check=True, timeout=5)
        self.assertEqual(json.loads(proc.stdout), read(body))
        self.assertEqual(proc.stderr, b"")

    def test_sse_matches_json_without_exposing_text_or_time(self):
        row = example()
        stream = read(FINISH + frame(row) + DONE)
        row["choices"] = [dict(index=0, finish_reason="stop", message=dict(content="hidden"))]
        self.assertEqual(inspect_capture(encode(row), stream=False, http_status=200), stream)
        self.assertEqual(stream, dict(state="detailed", completion_tokens=4, steps=2,
                                     k=5, accepted=2, drafted=7, per_step_accepted=[2, 0],
                                     per_step_drafted=[5, 2]))

    def test_missing_detail_and_no_usage(self):
        row = example()
        spec = row["metrics"]["speculative_decoding"]
        del spec["per_step_accepted"], spec["per_step_drafted"]
        self.assertEqual(read(FINISH + frame(row) + DONE)["state"], "summary")
        spec.update(num_spec_steps=0, num_accepted_draft_tokens=0, num_draft_tokens=0,
                    mean_acceptance_length=1, draft_acceptance_rate=0, acceptance_histogram=[0]*6)
        self.assertEqual(read(FINISH + frame(row) + DONE)["state"], "no_steps")
        row["metrics"] = {"mean_itl_ms": 8.5}
        self.assertEqual(read(FINISH + frame(row) + DONE)["state"], "missing")
        self.assertEqual(read(FINISH + DONE), {"state": "no_usage"})

    def test_no_silent_fallback_for_bad_metrics(self):
        for bad in (dict(per_step_accepted=None), dict(per_step_drafted=[5]),
                    dict(per_step_accepted=[2, False]), dict(per_step_accepted=[1, 1]),
                    dict(per_step_drafted=[1, 6]), dict(num_spec_steps=1),
                    dict(num_draft_tokens=6), dict(num_accepted_draft_tokens=3),
                    dict(acceptance_histogram=[1, 0, 1]), dict(draft_acceptance_rate=0.1),
                    dict(mean_acceptance_length=2.5), dict(num_spec_tokens=True)):
            row = example()
            row["metrics"]["speculative_decoding"].update(bad)
            with self.subTest(bad=bad):
                self.assertEqual(read(FINISH + frame(row) + DONE), {"state": "invalid"})

    def test_error_even_with_http_200_and_done(self):
        usage = frame(example())
        good = FINISH + usage + DONE
        self.assertEqual(inspect_capture(good, stream=True, http_status=502), {"state": "invalid"})
        for bad in (FINISH + usage, usage + DONE, good + DONE, FINISH + FINISH + usage + DONE,
                    FINISH + frame(dict(error=dict(message="private"))) + DONE,
                    FINISH + b"event: error\ndata: [DONE]\n\n", FINISH + usage + usage + DONE,
                    FINISH + usage.replace(b"synthetic", b"mixed") + DONE,
                    good.replace(b'"length"', b'"error"'), good.replace(b'"id":', b'"id":0,"id":'),
                    good.replace(b'"index": 0', b'"index": 1')):
            self.assertEqual(read(bad), {"state": "invalid"})

    def test_force_usage_progress_is_not_the_final_usage(self):
        progress = frame(dict(id="synthetic", choices=[dict(index=0, delta={})],
                              usage=dict(completion_tokens=1)))
        self.assertEqual(read(progress + FINISH + frame(example()) + DONE)["state"], "detailed")
        self.assertEqual(read(progress + FINISH + DONE), {"state": "invalid"})
        decreasing = progress.replace(b'"completion_tokens": 1', b'"completion_tokens": 5')
        self.assertEqual(read(decreasing + FINISH + frame(example()) + DONE), {"state": "invalid"})

    def test_bad_counter_and_intermediate_usage_cannot_claim_final_details(self):
        row = example()
        row["usage"]["completion_tokens"] = False
        self.assertEqual(read(FINISH + frame(row) + DONE), {"state": "invalid"})
        row["choices"] = [dict(index=0, finish_reason="stop", delta={})]
        self.assertEqual(read(frame(row) + DONE), {"state": "invalid"})


if __name__ == "__main__":
    unittest.main()
