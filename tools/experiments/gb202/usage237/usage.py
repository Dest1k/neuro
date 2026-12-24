# SPDX-License-Identifier: MIT
"""Observe one bounded synthetic SSE response. No requests, text or IDs in output."""
from collections import Counter
import json


def require(ok):
    if not ok:
        raise ValueError("invalid single-stream observation")


def unique(items):
    result = dict(items)
    require(len(items) == len(result))
    return result


def invalid(_):
    raise ValueError("nonfinite JSON value")


def gaps(times):
    return [b - a for a, b in zip(times, times[1:])]


def summarize(events, start_ns, expected_id, expected_tokens=192):
    """Use complete (SSE data bytes, monotonic ns) from one reader through EOF.

    The caller checks HTTP success, identity, body limits and normal completion.
    Only count deltas on choice events. The final usage row is a checksum.
    """
    require(type(start_ns) is int and start_ns >= 0)
    require(type(expected_id) is str and expected_id)
    require(type(expected_tokens) is int and expected_tokens > 0)
    done = finished = False
    last = start_ns
    visible, increments, observed = [], [], []
    prompt = final = None
    choices_seen = missing = previous = 0
    for raw, stamp in events:
        require(not done and type(stamp) is int and stamp >= last and type(raw) is bytes)
        last = stamp
        if raw == b"[DONE]":
            require(finished and final is not None)
            done = True
            continue
        require(final is None)
        try:
            row = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)
        except (ValueError, RecursionError):
            raise ValueError("bad event") from None
        require(type(row) is dict and row.get("error") is None and row.get("id") == expected_id)
        choices = row.get("choices")
        require(type(choices) is list and len(choices) <= 1)
        usage = row.get("usage")
        if usage is not None:
            require(type(usage) is dict)
            p, c, t = (usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
            require(all(type(x) is int for x in (p, c, t)))
            require(p > 0 and prompt in (None, p) and previous <= c <= expected_tokens and t == p + c)
            prompt = p
        if not choices:
            require(finished and usage is not None and c == expected_tokens)
            final = c
            continue
        choice = choices[0]
        require(not finished and type(choice) is dict and type(choice.get("index")) is int
                and choice["index"] == 0 and choice.get("finish_reason") in (None, "stop", "length"))
        delta = choice.get("delta")
        require(type(delta) is dict and not delta.get("tool_calls") and not delta.get("function_call"))
        text = delta.get("content")
        require(text is None or type(text) is str)
        if text and (visible or text.strip()):
            visible.append(stamp)
        finished = choice.get("finish_reason") is not None
        choices_seen += 1
        if usage is None:
            missing += 1
        elif c > previous:
            observed.append(stamp)
            increments.append(c - previous)
            previous = c
    require(done and visible)
    # Dropped samples make attribution to individual SSE events ambiguous.
    complete = not missing and final == previous
    out = dict(prompt_tokens=prompt, total_generated=final, choice_events=choices_seen,
               missing_usage=missing, visible_events=len(visible),
               first_content_ns=visible[0] - start_ns, last_content_ns=visible[-1] - start_ns,
               visible_gaps_ns=gaps(visible), done_ns=last - start_ns,
               counter_mode="continuous" if complete else
               ("final_only" if missing == choices_seen else "partial"))
    if complete:
        out.update(token_increments=increments, increment_gaps_ns=gaps(observed),
                   increment_histogram=dict(sorted(Counter(increments).items())),
                   first_increment_ns=observed[0] - start_ns)
    return out
