"""Portable checks of STEPADD1 evidence, with no server or r43 installation."""

import asyncio
import copy
import json
import sys
import unittest
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import replay_r43_stepadd as sa

K, P, Q, R = (key + "-1234abcd" for key in ("local", "peer", "probe", "next"))


class AdmissionEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads((ROOT / "reports/r43-stepadd-20261219.json").read_bytes())
        cls.original = report["original"]
        cls.probes = report["admission"]

    def test_exact_five_original_cases(self):
        raw = (json.dumps(self.original, sort_keys=True, indent=2) + "\n").encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "304824195f594de8e07bc0667b68c6759decd536df6fa1e373c655ff37ec7a4e",
        )
        self.assertEqual(
            set(self.original), {"ok", "cancel", "raise", "reject_client", "reject_plain"}
        )

    def test_registration_before_return(self):
        for mode, row in self.original.items():
            with self.subTest(mode=mode):
                rejected = mode.startswith("reject")
                self.assertEqual(row["created"], [P, K])
                self.assertEqual(row["attempted"], [P] if rejected else [P, K])
                self.assertEqual(row["returned"], [P, K] if mode == "ok" else [P])
                self.assertEqual(row["after_action"]["states"], [P] if rejected else [P, K])
                if rejected:
                    self.assertIsNone(row["paused"])
                    self.assertEqual(row["admission_reject"], [[K, 1, 1, 1]])
                else:
                    self.assertIsNone(row["paused"]["generate_q"])
                    self.assertEqual(row["paused"]["inner_queue"], K)
                    self.assertEqual(row["paused"]["maps"], row["after_action"])
                self.assertEqual(row["action"]["generate_q"], K if mode == "ok" else None)
                self.assertEqual(row["peer_yield"], ["peer", [33]])
                self.assertEqual(row["target_yield"], ["local", [11]] if mode == "ok" else None)
                self.assertEqual(row["close"], [P, K] if mode == "ok" else [P])
                self.assertEqual(
                    (row["abort"], row["abort_sink"], row["tasks_after_cleanup"]), ([], [], 0)
                )

    def test_abandoned_and_late_stop(self):
        for mode, row in self.original.items():
            abandoned = mode in ("cancel", "raise")
            self.assertEqual(row["consumer_gone"]["external"], {"local": [K]} if abandoned else {})
            self.assertEqual(row["consumer_gone"]["states"], [K] if abandoned else [])
            self.assertEqual(
                row["after_late_stop"],
                {"states": [], "external": {}, "unfinished": 0, "queued_tokens": 0},
            )
            self.assertEqual(row["unread"], ["local", [91]] if abandoned else None)
            self.assertIs(row["ready"], abandoned)
        self.assertEqual(self.original["cancel"]["action"]["outcome"], "CancelledError")
        self.assertEqual(self.original["raise"]["action"]["origin"], "RuntimeError")
        self.assertEqual(self.original["raise"]["action"]["outcome"], "EngineGenerateError")

    def test_separate_limits(self):
        cases = {
            ("requests", "absent"): ([2, 2], [2, 2], "QueueOverflowError", [1, 1]),
            ("requests", "delta"): ([2, 1], [2, 1], "QueueOverflowError", [1, 0]),
            ("requests", "stop"): ([1, 1], [2, 4], None, [0, 0]),
            ("tokens", "absent"): ([2, 2], [2, 2], "MaxQueuedTokensError", [1, 1]),
            ("tokens", "delta"): ([2, 1], [3, 4], None, [1, 0]),
            ("tokens", "stop"): ([1, 1], [2, 4], None, [0, 0]),
        }
        self.assertCountEqual(
            [(r["mode"], (r["limit"], r["late"])) for r in self.probes],
            product(("cancel", "raise"), cases),
        )
        for row in self.probes:
            key = row["limit"], row["late"]
            with self.subTest(mode=row["mode"], key=key):
                self.assertEqual(row["initial"], [2, 2])
                self.assertEqual(row["probe_prompt_tokens"], 3)
                actual = (
                    row["before_probe"],
                    row["during_probe"],
                    row["rejection"],
                    row["after_peer"],
                )
                self.assertEqual(actual, cases[key])

    def test_other_readers_and_cleanup(self):
        for row in self.probes:
            self.assertEqual(row["peer_yield"], ["peer", [33]])
            self.assertEqual(row["subsequent_yield"], ["next", [55]])
            self.assertEqual(row["close"], [P, R] if row["rejection"] else [Q, P, R])
            self.assertIs(row["target_registered"], row["late"] != "stop")
            self.assertEqual(row["unread"], None if row["late"] == "absent" else ["local", [91]])
            self.assertEqual(row["tasks_after_cleanup"], 0)


class ObservationChecks(unittest.TestCase):
    def test_state_copy_with_same_collector(self):
        q = NS(request_id=K)
        state = NS(queue=q, request_id=K, is_prefilling=True)
        processor = NS(request_states={K: state}, external_req_ids={"local": [K]})
        owner = NS(
            output_processor=processor,
            states={K: state},
            queues={K: q},
            get_num_unfinished_requests=lambda: 1,
            get_num_queued_tokens=lambda: 1,
        )
        sa.Case.maps(owner, K)
        processor.request_states[K] = copy.copy(state)
        with self.assertRaises(AssertionError):
            sa.Case.maps(owner, K)

    @staticmethod
    def output():
        return NS(
            request_id="local",
            prompt_token_ids=[7],
            finished=True,
            outputs=[NS(finish_reason="stop", token_ids=[91])],
        )

    def test_unread_copy_and_changed_prompt(self):
        out = self.output()
        q = NS(output=out, ready=asyncio.Event())
        q.ready.set()
        owner = NS(queues={K: q}, written={K: out}, closed=[])
        self.assertEqual(sa.Case.retained(owner, K), ["local", [91]])
        q.output = copy.copy(out)
        with self.assertRaises(AssertionError):
            sa.Case.retained(owner, K)
        q.output = out
        out.prompt_token_ids = [999]
        with self.assertRaises(AssertionError):
            sa.Case.retained(owner, K)

    def test_consumer_copy(self):
        async def sample(replace):
            out = self.output()
            owner = NS(queues={K: NS(output=None, ready=asyncio.Event())}, written={K: out})

            async def stream():
                yield copy.copy(out) if replace else out

            g = stream()
            try:
                return await sa.consume(owner, g, anext(g), K, 91)
            finally:
                await g.aclose()

        self.assertEqual(asyncio.run(sample(False)), ["local", [91]])
        with self.assertRaises(AssertionError):
            asyncio.run(sample(True))

    def test_changed_source_refused_before_parse(self):
        with TemporaryDirectory() as root:
            engine = Path(root) / "v1" / "engine"
            engine.mkdir(parents=True)
            (engine / "__init__.py").write_bytes(b"not valid code!")
            with self.assertRaisesRegex(ValueError, "r43 source mismatch"):
                sa.sy.sk.load_snapshot(Path(root), generation=True)


if __name__ == "__main__":
    unittest.main()
