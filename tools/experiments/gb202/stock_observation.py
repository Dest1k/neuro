"""Offline coverage of one stock miner on four GPUs. No drain or work inference."""

import re


def _all_enabled(mask):
    """The guest uses integer GPU indices. JSON object keys are strings."""
    return (isinstance(mask, dict) and len(mask) == 4
            and (all(type(k) is int and k in range(4) for k in mask)
                 or all(type(k) is str and k in {"0", "1", "2", "3"} for k in mask))
            and all(value is True for value in mask.values()))


def _run_scope(sample):
    if "scope" not in sample:
        # The host collector strips this after checking against its own status.
        return None
    status = sample["scope"]
    if (not isinstance(status, dict) or status.get("srb_state") != "running"
            or status.get("miner_running") is not True or status.get("miner_pause_mode") is not None
            or any(status.get(k) is not False for k in ("miner_paused", "gpu_unknown", "stop_failed"))
            or type(status.get("boot")) is not str or not status["boot"]
            or any(type(status.get(k)) is not int or status[k] < 0
                   for k in ("miner_generation", "runtime_generation"))):
        raise ValueError("invalid scope")
    return status["boot"], status["miner_generation"], status["runtime_generation"]


def coverage(samples, start_ns, end_ns, limit_ns):
    """Check a bounded interval on one monotonic clock. No sorting or gap filling.

    Supply every miner_gpu observation in order, preserving missing rows as None.
    Use either raw records with scope or host-checked records throughout.
    For complete collector rows use collected_coverage to retain generation checks.
    Window bounds must come from an independent observer on the same boot.
    This checks point observations only, never ownership between observations.
    """
    if (any(type(t) is not int for t in (start_ns, end_ns, limit_ns))
            or not 0 <= start_ns < end_ns or limit_ns <= 0):
        raise ValueError("invalid bounds")
    identity = None
    last_start = last_end = start_ns
    peak = count = 0
    for sample in samples:
        if not isinstance(sample, dict):
            raise ValueError("missing observation")
        run = sample.get("run_token")
        current = (run, _run_scope(sample))
        if type(run) is not str or not run or (identity is not None and current != identity):
            raise ValueError("missing or changed run")
        identity = current
        cards = sample.get("resident_gpus")
        if (type(cards) is not list or any(type(i) is not int for i in cards)
                or cards != [0, 1, 2, 3] or type(sample.get("resident_count")) is not int
                or sample["resident_count"] != 4):
            raise ValueError("incomplete presence")
        if (sample.get("source") != "miner_console" or type(sample.get("enabled_count")) is not int
                or sample["enabled_count"] != 4 or not _all_enabled(sample.get("known_enabled"))):
            raise ValueError("enablement unconfirmed")
        bounds = sample.get("interval_ns")
        if (type(bounds) is not list or len(bounds) != 2 or any(type(t) is not int for t in bounds)
                or not last_end <= bounds[0] <= bounds[1] <= end_ns
                or (count and bounds[0] <= last_start)):
            raise ValueError("invalid timing")
        # A query may have observed devices anywhere within its interval.
        # Bound the time from the previous earliest to this latest instant.
        peak = max(peak, bounds[1] - last_start)
        last_start, last_end = bounds
        count += 1
    if count < 2:
        raise ValueError("insufficient observations")
    peak = max(peak, end_ns - last_start)
    if peak > limit_ns:
        raise ValueError("coverage gap")
    return {"samples": count, "max_separation_bound_ns": peak}


def collected_coverage(rows, start_ns, end_ns, limit_ns, *, boot_id):
    """Check full schema-1 records against the independent window's boot.

    Keep the outer generations even though the collector removes the raw scope.
    Only miner evidence is assessed. Missing unrelated metrics do not imply a gap.
    """
    if type(boot_id) is not str or not boot_id:
        raise ValueError("missing observer boot")

    def observations():
        for row in rows:
            if (not isinstance(row, dict) or type(row.get("schema")) is not int
                    or row["schema"] != 1
                    or any(key in row for key in ("poll_error", "ssh_exit", "miner_parse_error",
                                                  "miner_gpu_parse_error"))):
                raise ValueError("invalid collector row")
            clock, missing = row.get("clock"), row.get("missing")
            if (type(clock) is not list or len(clock) != 2 or clock[1] != boot_id
                    or type(missing) is not list
                    or any(key in missing for key in ("clock", "miner", "miner_gpu"))):
                raise ValueError("missing or inconsistent collector evidence")
            status, obs = row.get("miner"), row.get("miner_gpu")
            if (not isinstance(status, dict) or not isinstance(obs, dict)
                    or "scope" in obs or "witness" in obs
                    or type(obs.get("run_token")) is not str
                    or not re.fullmatch(r"[a-f0-9]{64}", obs["run_token"])):
                raise ValueError("invalid collector identity")
            yield dict(obs, scope=dict(status, boot=boot_id))

    return coverage(observations(), start_ns, end_ns, limit_ns)
