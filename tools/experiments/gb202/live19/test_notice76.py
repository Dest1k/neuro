"""Synthetic Codex responses only. No app-server or session is contacted."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from notice76 import read_assignment


class FakeAppServer:
    def __init__(self):
        self.state = {"owner": "sol", "queue": "idle"}
        self.thread = {
            "id": "thread",
            "originator": "original-creator",
            "status": {"type": "idle"},
            "updatedAt": 100,
            "turns": [],
        }
        self.turns = [
            {"id": "current", "status": "completed", "completedAt": 102,
             "items": [], "itemsView": "notLoaded"},
            {"id": "previous", "status": "completed", "completedAt": 101,
             "items": [], "itemsView": "notLoaded"},
        ]
        self.items = [
            {"turnId": "current", "item": {"id": "input-1", "type": "userMessage",
             "content": [{"type": "text", "text": "current"}]}},
            {"turnId": "current", "item": {"id": "input-2", "type": "userMessage",
             "content": [{"type": "text", "text": "assignment"}]}},
        ]
        self.calls = []
        self.inject_late_turn = False

    def trusted_state(self):
        return deepcopy(self.state)

    def __call__(self, method, params):
        self.calls.append((method, deepcopy(params)))
        if method == "thread/read":
            return {"thread": deepcopy(self.thread)}
        if method == "thread/turns/list":
            return {"data": deepcopy(self.turns[:params["limit"]]), "nextCursor": None}
        if method == "thread/items/list":
            index = int(params["cursor"] or 0)
            entry = self.items[index]
            cursor = str(index + 1) if index + 1 < len(self.items) else None
            response = {"data": [deepcopy(entry)], "nextCursor": cursor}
            if cursor is None and self.inject_late_turn:
                self.turns.insert(0, {
                    "id": "late", "status": "completed", "completedAt": 103,
                    "items": [], "itemsView": "notLoaded",
                })
                self.inject_late_turn = False
            return response
        raise AssertionError(method)

    def verify(self):
        return read_assignment(self, self.trusted_state, thread_id="thread",
                               expected_state={"owner": "sol", "queue": "idle"})


class Notice76(unittest.TestCase):
    def test_stable_paginated_input_without_full_turn_hydration(self):
        fake = FakeAppServer()
        result = fake.verify()
        self.assertEqual(result, {
            "current_turn_id": "current",
            "previous_turn_id": "previous",
            "input_parts": ("current", "assignment"),
        })
        reads = [params for method, params in fake.calls if method == "thread/read"]
        self.assertTrue(all(params["includeTurns"] is False for params in reads))
        turns = [params for method, params in fake.calls if method == "thread/turns/list"]
        self.assertEqual(len(turns), 2)
        self.assertTrue(all(params["itemsView"] == "notLoaded" for params in turns))
        items = [params for method, params in fake.calls if method == "thread/items/list"]
        self.assertEqual(len(items), 2)
        self.assertTrue(all(params["turnId"] == "current" for params in items))

    def test_new_head_after_current_input_closes_entry(self):
        fake = FakeAppServer()
        fake.inject_late_turn = True
        with self.assertRaisesRegex(ValueError, "turn queue changed"):
            fake.verify()

    def test_previous_completion_is_required_before_reading_input(self):
        fake = FakeAppServer()
        fake.turns[1]["completedAt"] = None
        with self.assertRaisesRegex(ValueError, "previous turn incomplete"):
            fake.verify()
        self.assertFalse(any(method == "thread/items/list" for method, _ in fake.calls))

    def test_an_item_from_another_turn_is_not_current_input(self):
        fake = FakeAppServer()
        fake.items[0]["turnId"] = "previous"
        with self.assertRaisesRegex(ValueError, "mixed turns"):
            fake.verify()


if __name__ == "__main__":
    unittest.main()
