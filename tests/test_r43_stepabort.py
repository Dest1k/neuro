"""Portable checks of the r43 cancellation record. No service or model required."""

import asyncio
import json
import sys
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import replay_r43_stepabort as sa


class AbortTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {}
        for line in (ROOT / "reports/r43-stepabort-20261219.jsonl").read_bytes().splitlines():
            record = json.loads(line)
            name = record.pop("case")
            if name in cls.cases:
                raise ValueError(f"duplicate case {name}")
            record["events"] = [
                tuple(tuple(x) if isinstance(x, list) else x for x in event)
                for event in record["events"]
            ]
            cls.cases[name] = record

    def test_exact_matrix_and_transcripts(self):
        matrix = [*sa.scenarios(), *sa.scenarios(extra=True)]
        self.assertEqual(len(matrix), 35)
        self.assertEqual(list(self.cases), [f"{s}/{f}" for s, f in matrix])
        for size, fault in matrix:
            with self.subTest(size=size, fault=fault):
                sa.check(size, fault, self.cases[f"{size}/{fault}"])

    def test_original_bytes(self):
        original = {f"{s}/{f}": self.cases[f"{s}/{f}"] for s, f in sa.scenarios()}
        data = {
            "paired_cases": 23,
            "handler_tasks_awaited": 46,
            "extra_tasks": 0,
            "cases": original,
        }
        raw = (json.dumps(data, indent=2) + "\n").encode()
        self.assertEqual(
            sha256(raw).hexdigest(),
            "df4af542dc15d98e7e8958e3862cea15a27b6a1026b47c57d83827621c274ef0",
        )

    def reject(self, name, **updates):
        size, fault = name.split("/")
        with self.assertRaises(AssertionError, msg=name):
            sa.check(int(size), fault, {**self.cases[name], **updates})

    def test_missing_and_reordered_effects(self):
        for name, row in self.cases.items():
            events = row["events"]
            for i in range(len(events)):
                self.reject(name, events=events[:i] + events[i + 1 :])
                if i:
                    swapped = events.copy()
                    swapped[i - 1], swapped[i] = swapped[i], swapped[i - 1]
                    self.reject(name, events=swapped)
            self.reject(name, events=[*events, events[-1]])
            self.reject(name, extra_tasks=1)
            self.reject(name, remaining_states=["unknown"])
            self.reject(name, read={})

    def test_wrong_exception_width_and_phase(self):
        for name, old, bad in [
            (
                "3/raise_abort",
                ("put_error", "active", "AbortFailure"),
                ("put_error", "active", "Late"),
            ),
            ("3/after_put", ("put", "active", 5, None), ("put", "active", 4, None)),
        ]:
            events = self.cases[name]["events"].copy()
            events[events.index(old)] = bad
            self.reject(name, events=events)
        for name, old, before in [
            ("3/raise_abort", ("await_throw", "AbortFailure"), ("task_end", "returned")),
            ("3/cancel_wait", ("await_throw", "CancelledError"), ("waiting", "abort")),
        ]:
            events = self.cases[name]["events"].copy()
            events.remove(old)
            events.insert(events.index(before), old)
            self.reject(name, events=events)

    def test_abort_keys_on_late_failure(self):
        for size, single, multi in [
            (5, [], []),
            (3, [("string",)], [("active", "string")]),
            (2, [], [("active",)]),
            (1, [("string",)], [("active",), ("string",)]),
        ]:
            for fault, expected in [
                ("before_put", single),
                ("after_put", single),
                ("multi_after_put", multi),
            ]:
                events = self.cases[f"{size}/{fault}"]["events"]
                for key in ("abort_enter", "abort_exit", "await_return"):
                    self.assertEqual([e[1] for e in events if e[0] == key], expected)

    def test_ready_future_does_not_confirm_return(self):
        for size in sa.SIZES:
            record = self.cases[f"{size}/cancel_ready"]
            events = record["events"].copy()
            events.remove(("future_ready", "abort"))
            self.assertEqual({**record, "events": events}, self.cases[f"{size}/cancel_wait"])
            self.assertTrue(
                {"propagate", "abort_exit", "await_return"}.isdisjoint(e[0] for e in events)
            )
            self.assertEqual(
                events[-2:], [("await_throw", "CancelledError"), ("task_end", "cancelled")]
            )

    def test_packet_payload_and_local_stop(self):
        ids = (200, 201, 202, 203, 204)
        sa.check_packet("active", ("packet", "active", ids, "stop", "fixture"), True)
        for packet in [
            ("packet", "active", ids[::-1], "stop", "fixture"),
            ("packet", "active", ids, None, None),
            ("packet", "string", ids, "stop", "fixture"),
        ]:
            with self.assertRaises(AssertionError):
                sa.check_packet("active", packet, True)

    def test_source_pin_precedes_parsing(self):
        with TemporaryDirectory() as d:
            source = Path(d) / sa.ASYNC_LLM
            source.parent.mkdir(parents=True)
            source.write_bytes(b"not valid python !")
            with self.assertRaisesRegex(ValueError, "r43 source mismatch"):
                sa.load_snapshot(Path(d))


class CoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_before_resumption(self):
        for fault in ("cancel_wait", "cancel_ready"):
            with self.subTest(fault=fault):
                events = []
                core = sa.FakeCore(None, fault, events)
                async with asyncio.timeout(1), asyncio.TaskGroup() as group:
                    task = group.create_task(core.abort_requests_async(["string"]))
                    self.assertEqual(await core.signal, "abort")
                    if fault == "cancel_ready":
                        core.pending.set_result("resolved")
                    self.assertTrue(task.cancel())
                self.assertTrue(task.cancelled())
                self.assertEqual(core.pending.cancelled(), fault == "cancel_wait")
                if fault == "cancel_ready":
                    self.assertEqual(core.pending.result(), "resolved")
                self.assertEqual(
                    events,
                    [("abort_enter", ("string",)), ("waiting", "abort"), ("interrupted", "abort")],
                )


if __name__ == "__main__":
    unittest.main()
