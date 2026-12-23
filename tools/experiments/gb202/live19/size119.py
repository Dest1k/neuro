"""Bounded inventory pages for the existing retire83 readback protocol.

This is a transport fragment only. It does not change proof verification,
worker authorization, data chunks, cleanup or any admission decision.
"""

import hashlib
import json
import re

ITEM_STEP = 1024
LIMIT = 800_000


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("ascii")


def inventory_pages(items):
    if type(items) is not dict or any(type(key) is not str for key in items):
        raise ValueError("invalid inventory")
    keys = sorted(items)
    digest = hashlib.sha256(_json(items)).hexdigest()
    offsets = range(0, len(keys), ITEM_STEP) if keys else (0,)
    for offset in offsets:
        part = {key: items[key] for key in keys[offset:offset + ITEM_STEP]}
        following = offset + len(part)
        page = dict(item_offset=offset, items=part, item_total=len(keys),
                    next_item_offset=following if following < len(keys) else None,
                    inventory=digest)
        if len(_json(page)) >= LIMIT:
            raise ValueError("single page exceeds inventory limit")
        yield page


def restore_inventory(pages):
    if type(pages) is not list or not pages:
        raise ValueError("missing inventory pages")
    restored = {}
    expected = 0
    total = digest = last = None
    finished = False
    for page in pages:
        if finished or type(page) is not dict or set(page) != {
                "item_offset", "items", "item_total", "next_item_offset", "inventory"}:
            raise ValueError("unexpected inventory page")
        if len(_json(page)) >= LIMIT:
            raise ValueError("oversize inventory page")
        if (type(page["item_offset"]) is not int or page["item_offset"] != expected
                or type(page["item_total"]) is not int
                or page["item_total"] < 0
                or type(page["inventory"]) is not str
                or re.fullmatch("[0-9a-f]{64}", page["inventory"]) is None):
            raise ValueError("inventory page binding")
        if total is None:
            total, digest = page["item_total"], page["inventory"]
        elif (page["item_total"], page["inventory"]) != (total, digest):
            raise ValueError("changed inventory")
        part = page["items"]
        if (type(part) is not dict or len(part) > ITEM_STEP
                or any(type(key) is not str for key in part)
                or list(part) != sorted(part) or restored.keys() & part.keys()
                or not part and (total != 0 or len(pages) != 1)):
            raise ValueError("invalid inventory entries")
        keys = list(part)
        if keys and last is not None and keys[0] <= last:
            raise ValueError("inventory key order")
        if keys:
            last = keys[-1]
        following = page["next_item_offset"]
        if following is not None and (type(following) is not int
                                      or following != expected + len(part)):
            raise ValueError("inventory page chain")
        restored.update(part)
        expected += len(part)
        finished = following is None
    if not finished or expected != total:
        raise ValueError("incomplete inventory")
    if hashlib.sha256(_json(restored)).hexdigest() != digest:
        raise ValueError("inventory digest")
    return restored
