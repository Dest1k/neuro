"""Offline phase energy for a four-card bench_fleet_window report.

The report supplies the eight synthetic calls: warm-up 0, baseline 1-3,
controlled 4-6 and post-check 7. Energy is summed only over group windows
from the common request_in_ns to the slowest done_ns in each measured call.
Pauses between groups are excluded. A parallel pair is one group window, so
its cards are integrated once and its tokens are summed once per stream.

Every card's board power covers all loads on that GPU. Proof and SLO rules
are outside this module and are not changed.
"""
import math

if __package__:
    from .bench_vllm_residual import request_binding
    from .fleet_energy import summarize_energy
else:
    from bench_vllm_residual import request_binding
    from fleet_energy import summarize_energy

__all__ = ["summarize_phase_energy"]

_NS_LIMIT = 2**63
_DEVICE_LIMIT = 2**31
_EXPECTED_SIZES = (1, 1, 1, 2, 1, 1, 2, 1)
_MEASURED = (1, 2, 3, 4, 5, 6)


def _integer(value, name, low=0, high=_NS_LIMIT):
    if type(value) is not int or not low <= value < high:
        raise ValueError(f"{name} must be an integer in [{low}, {high})")
    return value


def _validated_devices(report, devices):
    if not isinstance(report, dict):
        raise ValueError("report must be a dict")
    if report.get("finished", True) is not True:
        raise ValueError("incomplete fleet window")
    report_devices = report.get("devices")
    if not isinstance(report_devices, list) or len(report_devices) != 4:
        raise ValueError("report devices must contain four card indices")
    for device in report_devices:
        _integer(device, "report device", 0, _DEVICE_LIMIT)
    if len(set(report_devices)) != 4:
        raise ValueError("report devices must be unique")
    if not isinstance(devices, dict) or len(devices) != 4:
        raise ValueError("devices must map four card indices")
    for device in devices:
        _integer(device, "device index", 0, _DEVICE_LIMIT)
    if set(devices) != set(report_devices):
        raise ValueError("devices do not match report devices")
    # summarize_energy checks the full UUID format and case aliases.
    return report_devices


def _validate_calls(report):
    calls = report.get("calls")
    if not isinstance(calls, list) or len(calls) != 8:
        raise ValueError("report must contain eight calls")
    # Warm-up 0 and post-check 7 are deliberately skipped. Only the six
    # measured calls need the exact harness index, mode and batch size.
    for index in _MEASURED:
        call = calls[index]
        if not isinstance(call, dict):
            raise ValueError("each measured call must be a dict")
        if _integer(call.get("index"), "call index", 0, 8) != index:
            raise ValueError("call indices are not in report order")
        controlled = call.get("controlled")
        if type(controlled) is not bool or controlled != (4 <= index <= 6):
            raise ValueError("call control flags are mixed")
        batch = call.get("batch")
        if not isinstance(batch, list) or len(batch) != _EXPECTED_SIZES[index]:
            raise ValueError("call batch size does not match its phase")
        if any(not isinstance(row, dict) for row in batch):
            raise ValueError("each measured batch must contain dict rows")
    if request_binding(calls[1:7]) == "invalid":
        raise ValueError("invalid measured request IDs")
    return calls


def _group_bounds(call):
    entry = _integer(call["batch"][0].get("request_in_ns"), "request_in_ns")
    starts, ends = [], []
    tokens = 0
    for row in call["batch"]:
        if row.get("ok") is not True or row.get("error") is not None:
            raise ValueError("successful call required for phase energy")
        if "http_status" in row and _integer(row["http_status"], "http_status") != 200:
            raise ValueError("unsuccessful HTTP response")
        if row.get("finish_reason") not in (None, "stop", "length"):
            raise ValueError("unsuccessful stream termination")
        if _integer(row.get("request_in_ns"), "request_in_ns") != entry:
            raise ValueError("streams in one group do not share request_in_ns")
        start, first, last, done = (_integer(row.get(k), k) for k in
                                    ("start_ns", "first_ns", "last_ns", "done_ns"))
        if not entry <= start < first <= last <= done:
            raise ValueError("request timestamps contradict the payload span")
        # A compact fixture may omit chunk details. When present, the raw
        # trace must agree with the timestamps defining the measured span.
        if "chunk_ns" in row or "chunks" in row:
            stamps = row.get("chunk_ns")
            if (not isinstance(stamps, list) or not stamps
                    or _integer(row.get("chunks"), "chunks") != len(stamps)
                    or not all(type(t) is int for t in stamps)
                    or stamps[0] != first or stamps[-1] != last
                    or any(b < a for a, b in zip(stamps, stamps[1:]))):
                raise ValueError("chunk times contradict the request")
        starts.append(start)
        ends.append(done)
        # Match the upper bound enforced by the synthetic request client.
        tokens += _integer(row.get("completion_tokens"), "completion_tokens", 1, 2049)
    if max(starts) >= min(ends):
        raise ValueError("the parallel HTTP requests must overlap")
    return entry, max(ends), tokens


def _phase(groups, report_devices):
    duration_ns = sum(group["duration_ns"] for group in groups)
    energy_j = math.fsum(group["energy_j"] for group in groups)
    tokens = sum(group["tokens"] for group in groups)
    per_device = {}
    for device in report_devices:
        key = str(device)
        # All groups use the same validated device map and sample series.
        cards = [group["per_device"][key] for group in groups]
        card_energy = math.fsum(card["energy_j"] for card in cards)
        per_device[key] = dict(uuid=cards[0]["uuid"], energy_j=card_energy,
                               mean_power_w=card_energy * 1e9 / duration_ns,
                               peak_temp_c=max(c["peak_temp_c"] for c in cards),
                               peak_used_bytes=max(c["peak_used_bytes"] for c in cards),
                               total_bytes=cards[0]["total_bytes"])
    return dict(energy_j=energy_j, duration_ns=duration_ns,
                mean_power_w=energy_j * 1e9 / duration_ns,
                tokens=tokens, j_per_token=energy_j / tokens,
                per_device=per_device, groups=groups)


def summarize_phase_energy(report, samples, devices, *, max_gap_ns):
    """Summarize baseline 1-3 and controlled 4-6 from a fleet-window report.

    ``devices`` must contain exactly the four indices in report["devices"].
    Warm-up call 0 and post-check call 7 are skipped entirely. The measured
    calls 1-6 must carry the exact harness index, control mode and batch size.
    Every measured stream must succeed, share one request_in_ns, and carry a
    completion-token count in [1, 2048]. Both HTTP intervals in a parallel
    pair must overlap. The pair contributes one window and one token sum.

    Each group is integrated by fleet_energy.summarize_energy over
    [request_in_ns, max(done_ns)]. Phase duration is the sum of group
    durations, so pauses between groups are excluded. Phase mean power is
    total card energy over that summed duration. Per-card peaks are maxima
    of real samples inside the measured group windows.
    """
    report_devices = _validated_devices(report, devices)
    calls = _validate_calls(report)
    _integer(max_gap_ns, "max_gap_ns", 1, _NS_LIMIT)

    groups = []
    previous_done = None
    for index in _MEASURED:
        call = calls[index]
        entry, done, tokens = _group_bounds(call)
        if previous_done is not None and entry < previous_done:
            raise ValueError("measured groups overlap or are out of order")
        previous_done = done
        summary = summarize_energy(samples, devices, entry, done, max_gap_ns=max_gap_ns)
        energy_j = summary["total_energy_j"]
        groups.append(dict(
            index=index,
            controlled=call["controlled"],
            request_in_ns=entry,
            done_ns=done,
            duration_ns=done - entry,
            energy_j=energy_j,
            mean_power_w=summary["mean_power_w"],
            tokens=tokens,
            j_per_token=energy_j / tokens,
            per_device=summary["per_device"],
        ))

    return dict(baseline=_phase(groups[:3], report_devices),
                controlled=_phase(groups[3:], report_devices))
