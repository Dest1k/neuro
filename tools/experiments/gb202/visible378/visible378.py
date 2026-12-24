# SPDX-License-Identifier: MIT
"""Conservative continuous-usage prefix confirmation without token timestamps."""


def _unknown(reason):
    return dict(status="unknown", reason=reason, confirmed_tokens=0,
                confirmed_steps=0, first_ordinal=None, last_ordinal=None,
                partial_next_tokens=0, exact_intervals_ns=None, per_token_itl=None)


def confirm_prefix(steps, usages, *, final_usage=None, done=False, clock_id,
                   generation=1):
    if steps is None:
        return _unknown("missing-step-ledger")
    if not steps:
        return _unknown("incomplete-coverage")
    total = 0
    for index, step in enumerate(steps):
        if step["step_index"] != index:
            return _unknown("incomplete-coverage")
        if step["generation"] != generation:
            return _unknown("generation-mismatch")
        if step["clock_id"] != clock_id:
            return _unknown("clock-mismatch")
        tokens = step["tokens_after_truncation"]
        if type(tokens) is not int or tokens < 0:
            return _unknown("incomplete-coverage")
        total += tokens

    full_steps = 0
    confirmed_tokens = 0
    last_ordinal = None
    previous_count = 0
    for usage in usages:
        if usage["generation"] != generation:
            return _unknown("generation-mismatch")
        if usage["clock_id"] != clock_id:
            return _unknown("clock-mismatch")
        count = usage["completion_tokens"]
        if type(count) is not int or count < previous_count:
            return _unknown("counter-order")
        if count > total:
            return _unknown("count-mismatch")
        full_steps = 0
        confirmed_tokens = 0
        last_ordinal = None
        for index, step in enumerate(steps):
            next_total = confirmed_tokens + step["tokens_after_truncation"]
            if next_total > count:
                break
            confirmed_tokens = next_total
            full_steps += 1
            last_ordinal = index
        previous_count = count

    if done:
        if final_usage is None:
            return _unknown("final-usage-missing")
        if (final_usage != total or not usages
                or usages[-1]["completion_tokens"] != final_usage):
            return _unknown("final-usage-mismatch")
        if confirmed_tokens != total:
            return _unknown("final-usage-mismatch")
        status = "confirmed"
    else:
        status = "partial"
    partial_next = previous_count - confirmed_tokens if full_steps < len(steps) else 0
    return dict(status=status, reason=None,
                confirmed_tokens=confirmed_tokens,
                confirmed_steps=full_steps,
                first_ordinal=0,
                last_ordinal=last_ordinal,
                partial_next_tokens=partial_next,
                exact_intervals_ns=None, per_token_itl=None)


def first_useful(events):
    for event in events:
        value = (event.get("content") or event.get("reasoning")
                 or event.get("reasoning_content"))
        if type(value) is str and value.strip():
            return event["visible_ns"]
    return None
