"""Offline CACHE82 matching of planned requests and published long-cache evidence."""

from re import fullmatch


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _timestamp(row, key):
    require(type(row[key]) is int and row[key] >= 0, "invalid time")


def compare_observation(control, trial, expected):
    """Compare one planned RID without selecting by latency or completion order."""
    for field in ("rid", "body_sha256", "response_sha256", "prompt_tokens", "completion_tokens"):
        require(control[field] == trial[field] == expected[field], "request plan mismatch")
    for field in ("mode", "position", "planned_offset_ns", "check_order",
                  "model_config_sha256", "cache_policy"):
        require(control[field] == trial[field] == expected[field],
                "preplanned condition mismatch")
    for field in ("initial_running", "initial_waiting"):
        require(control[field] == trial[field], "experimental condition mismatch")
    require(control["kraken"] is False and trial["kraken"] is True, "wrong pair roles")
    for row in (control, trial):
        require(row["mode"] in ("single", "sequential", "parallel")
                and row["check_order"] in ("serial", "parallel"), "unknown experiment mode")
        require(row["cache_policy"] == "preserve", "cache mutation is not comparable")
        require(type(row["model_config_sha256"]) is str
                and fullmatch("[0-9a-f]{64}", row["model_config_sha256"]) is not None,
                "invalid model identity")
        for field in ("position", "planned_offset_ns", "initial_running", "initial_waiting"):
            require(type(row[field]) is int and row[field] >= 0, "invalid cohort geometry")
        require(row["cache_source"] in ("usage", "counter_delta"), "unknown cache evidence")
        require(type(row["cache_tokens"]) is int
                and 0 <= row["cache_tokens"] <= row["prompt_tokens"], "invalid cache count")
        require(all(row[key] is True for key in ("ok", "error_free", "digest_match",
                                                "assignment_match", "answer_correct")),
                "invalid response")
        require(row["http_status"] == 200, "HTTP failure")
        _timestamp(row, "start_ns")
        _timestamp(row, "finish_ns")
        require(type(row["completion_rank"]) is int and row["completion_rank"] > 0,
                "invalid completion rank")
        require(row["start_ns"] < row["finish_ns"], "invalid duration")
    require(control["cache_tokens"] == trial["cache_tokens"], "cache mismatch")
    return dict(rid=control["rid"], cache_tokens=control["cache_tokens"],
                position=control["position"],
                completion_rank_delta=trial["completion_rank"] - control["completion_rank"],
                elapsed_delta_ns=((trial["finish_ns"] - trial["start_ns"])
                                  - (control["finish_ns"] - control["start_ns"])))


def _by_rid(rows):
    require(type(rows) is list, "invalid series")
    result = {}
    for row in rows:
        rid = row["rid"]
        require(rid not in result, "duplicate RID")
        result[rid] = row
    return result


def compare_series(control, trial, plan):
    """Require every planned RID exactly once and return results in plan order."""
    require(type(plan) is list and 1 <= len(plan) <= 8, "invalid plan")
    require(len({entry["rid"] for entry in plan}) == len(plan), "duplicate plan RID")
    for entry in plan:
        for field, pattern in (("rid", "[0-9a-f]{32}"), ("body_sha256", "[0-9a-f]{64}"),
                               ("response_sha256", "[0-9a-f]{64}")):
            require(type(entry[field]) is str and fullmatch(pattern, entry[field]) is not None,
                    "invalid plan identity")
        for field in ("prompt_tokens", "completion_tokens", "position", "planned_offset_ns"):
            require(type(entry[field]) is int and entry[field] >= 0, "invalid plan values")
        require(entry["mode"] in ("single", "sequential", "parallel")
                and entry["check_order"] in ("serial", "parallel")
                and entry["cache_policy"] == "preserve"
                and type(entry["model_config_sha256"]) is str
                and fullmatch("[0-9a-f]{64}", entry["model_config_sha256"]) is not None,
                "invalid plan conditions")
    left, right = _by_rid(control), _by_rid(trial)
    expected_rids = {entry["rid"] for entry in plan}
    require(set(left) == set(right) == expected_rids, "missing or extra request")
    result = [compare_observation(left[entry["rid"]], right[entry["rid"]], entry)
              for entry in plan]
    for rows in (left, right):
        require(sorted(row["completion_rank"] for row in rows.values())
                == list(range(1, len(plan) + 1)), "incomplete completion order")
    require([row["position"] for row in result] == list(range(len(plan))),
            "non-contiguous plan positions")
    return result


def assess_long_cache(document):
    """Use only published A06/B07 evidence; never manufacture missing cache data."""
    left, right = document["A06"], document["B07"]
    for row in (left, right):
        require(row["control_delivered"] == 1 and row["recovered"] is True,
                "incomplete request or recovery")
        require(row["engine"]["valid"] is True, "invalid engine evidence")
        prompt, completion = row["input_output"]
        require(row["engine"]["deltas"]["prompt_tokens_total"] == prompt
                and row["engine"]["deltas"]["generation_tokens_total"] == completion,
                "engine profile mismatch")
        for field in ("cache_tokens", "cached_from_usage", "cache_delta"):
            require(type(row[field]) is int and 0 <= row[field] <= prompt,
                    "missing or invalid cache evidence")
        require(row["cache_tokens"] == row["cached_from_usage"] == row["cache_delta"],
                "inconsistent cache evidence")
    require(left["input_output"] == right["input_output"], "profile mismatch")
    matched = document["matched"]
    required = ("authority", "cache", "engine_consistent", "profile", "signatures")
    require(all(type(matched[key]) is bool for key in required), "missing match evidence")
    eligible = (all(matched[key] for key in required)
                and left["cache_tokens"] == right["cache_tokens"])
    cache_mismatch = (left["cache_tokens"] != right["cache_tokens"]
                      or matched["cache"] is not True)
    result = dict(eligible=eligible,
                  reason=(None if eligible else
                          "cache mismatch" if cache_mismatch else "ineligible evidence"),
                  cache_tokens=[left["cache_tokens"], right["cache_tokens"]])
    require(type(document["comparison_eligible"]) is bool
            and result["eligible"] is document["comparison_eligible"],
            "published verdict mismatch")
    return result
