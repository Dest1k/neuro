"""Offline model of the minimal Codex assignment read. Never dispatches."""


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _thread(call, thread_id):
    response = call("thread/read", {"threadId": thread_id, "includeTurns": False})
    thread = response["thread"]
    _require(thread["id"] == thread_id and thread["turns"] == [], "unexpected thread")
    return thread


def _turns(call, thread_id):
    response = call("thread/turns/list", {
        "threadId": thread_id,
        "cursor": None,
        "limit": 2,
        "sortDirection": "desc",
        "itemsView": "notLoaded",
    })
    rows = response["data"]
    _require(type(rows) is list and len(rows) == 2, "two turns required")
    _require(len({row["id"] for row in rows}) == 2, "duplicate turns")
    for row in rows:
        _require(row["itemsView"] == "notLoaded" and row["items"] == [],
                 "unexpected turn hydration")
    previous = rows[1]
    _require(previous["status"] == "completed" and type(previous["completedAt"]) is int,
             "previous turn incomplete")
    return rows


def _current_input(call, thread_id, turn_id):
    parts = []
    cursor = None
    seen = set()
    for _ in range(64):
        _require(cursor is None or type(cursor) is str and cursor not in seen,
                 "repeated item cursor")
        if cursor is not None:
            seen.add(cursor)
        response = call("thread/items/list", {
            "threadId": thread_id,
            "turnId": turn_id,
            "cursor": cursor,
            "limit": 16,
            "sortDirection": "asc",
        })
        for entry in response["data"]:
            _require(entry["turnId"] == turn_id, "mixed turns")
            item = entry["item"]
            if item["type"] != "userMessage":
                continue
            for content in item["content"]:
                _require(content["type"] == "text", "non-text assignment")
                parts.append(content["text"])
        cursor = response.get("nextCursor")
        if cursor is None:
            _require(bool(parts), "missing current input")
            return tuple(parts)
    raise ValueError("unbounded item history")


def read_assignment(call, trusted_state, *, thread_id, expected_state):
    before_state = trusted_state()
    _require(before_state == expected_state, "unexpected owner or queue")
    before_thread = _thread(call, thread_id)
    before_turns = _turns(call, thread_id)
    current = before_turns[0]
    parts = _current_input(call, thread_id, current["id"])
    after_turns = _turns(call, thread_id)
    after_thread = _thread(call, thread_id)
    after_state = trusted_state()
    _require(after_state == before_state, "owner or queue changed")
    _require(after_thread == before_thread, "thread changed")
    _require(after_turns == before_turns, "turn queue changed")
    return {
        "current_turn_id": current["id"],
        "previous_turn_id": before_turns[1]["id"],
        "input_parts": parts,
    }
