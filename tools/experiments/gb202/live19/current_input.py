"""Confirm the current user input without reading the preceding turn's items."""


def require(condition):
    if not condition:
        raise ValueError("incomplete or inconsistent turn evidence")


async def current_input(call, thread, expected):
    async def headers():
        result = await call("thread/turns/list", dict(
            threadId=thread, limit=2, sortDirection="desc", itemsView="notLoaded"))
        revision = result["itemsRevision"]
        require(type(revision) is str and revision)
        pair = result["data"]
        require(type(pair) is list and len(pair) == 2)
        current, previous = pair
        require(current["id"] == expected and previous["id"] != expected)
        require(current["rootTurnId"] == expected and current["status"] == "inProgress")
        require(current["completedAt"] is None and previous["status"] == "completed")
        require(type(previous["completedAt"]) is int and type(current["startedAt"]) is int)
        require(0 < previous["completedAt"] <= current["startedAt"])
        for turn in pair:
            require(turn["itemsView"] == "notLoaded" and turn["items"] == [])
        return revision, pair

    revision, pair = await headers()
    cursor = None
    cursors, identifiers = set(), set()
    user = None
    for _ in range(16):
        params = dict(threadId=thread, turnId=expected, limit=100,
                      sortDirection="asc", deferImages=True,
                      deferOutput=dict(commandExecution=True, mcpToolCall=True))
        if cursor is not None:
            params["cursor"] = cursor
        result = await call("thread/items/list", params)
        page = result["data"]
        require(type(page) is list and 0 < len(page) <= 100)
        for row in page:
            require(row["turnId"] == expected)
            item = row["item"]
            ident = item["id"]
            require(type(ident) is str and ident and ident not in identifiers)
            identifiers.add(ident)
            require(type(item["type"]) is str and item["type"])
            if item["type"] == "userMessage":
                require(user is None and row.get("outputDeferred", False) is False)
                for key in ("startedAtMs", "completedAtMs"):
                    require(type(row[key]) is int and item.get(key, row[key]) == row[key])
                user = dict(item, startedAtMs=row["startedAtMs"], completedAtMs=row["completedAtMs"])
        cursor = result["nextCursor"]
        if cursor is None:
            break
        require(type(cursor) is str and cursor and cursor not in cursors)
        cursors.add(cursor)
    else:
        raise ValueError("incomplete item list")
    require(user is not None)
    require((revision, pair) == await headers())
    return [dict(pair[0], items=[user]), pair[1]]
