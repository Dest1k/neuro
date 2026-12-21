"""Route ordinary NSTEP and HOSTMARKS47 evidence without mixing their contracts."""

if __package__:
    from .attempt_profile import timings as nstep_timings
    from .experiments.gb202.hostmarks47.read_host import timings as host_timings
else:
    from attempt_profile import timings as nstep_timings
    from experiments.gb202.hostmarks47.read_host import timings as host_timings

MARKER = b"NHOSTMARKS47 1\n"
PREFIX = b"NHOSTMARKS47"


def timings(output, attempts, expected=None):
    if type(output) is not bytes:
        raise ValueError("profile output must be bytes")
    if expected not in (None, "HOSTMARKS47", "NSTEP"):
        raise ValueError("unknown profile role")
    if expected == "HOSTMARKS47" and PREFIX not in output:
        raise ValueError("missing HOSTMARKS47 marker")
    if expected == "NSTEP" and PREFIX in output:
        raise ValueError("unexpected HOSTMARKS47 marker")
    if PREFIX in output:
        lines = output.splitlines(keepends=True)
        if sum(line == MARKER for line in lines) != 1:
            raise ValueError("missing or duplicate HOSTMARKS47 marker")
        if any(line.startswith(PREFIX) and line != MARKER for line in lines):
            raise ValueError("invalid HOSTMARKS47 marker")
        marker_index = lines.index(MARKER)
        if any(line.startswith(b"NSTEP") for line in lines[:marker_index]):
            raise ValueError("NSTEP record before HOSTMARKS47 marker")
        if any(line.startswith(b"NSTEP1") for line in lines):
            raise ValueError("mixed HOSTMARKS47 and NSTEP1 evidence")
        records = [line for line in lines[marker_index + 1:] if line.startswith(b"NSTEP")]
        profile = host_timings(MARKER + b"".join(records), attempts)
        return profile, [line.decode("ascii").rstrip("\n") for line in records], "HOSTMARKS47"
    profile = nstep_timings(output, attempts)
    records = [line for line in output.splitlines() if line.startswith(b"NSTEP")]
    return profile, [line.decode("ascii") for line in records], None
