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
    """Parse a profile with optional worker prefix. Exclude the final counters."""
    if type(output) is not bytes:
        raise ValueError("profile output must be bytes")
    if expected not in (None, "HOSTMARKS47", "NSTEP"):
        raise ValueError("unknown profile role")
    if expected == "HOSTMARKS47" and PREFIX not in output:
        raise ValueError("missing HOSTMARKS47 marker")
    if expected == "NSTEP" and PREFIX in output:
        raise ValueError("unexpected HOSTMARKS47 marker")
    if PREFIX in output:
        prefix, marker, records = output.partition(MARKER)
        if not marker or (prefix and not prefix.endswith(b"\n")) or PREFIX in prefix:
            raise ValueError("invalid HOSTMARKS47 marker")
        if b"NSTEP" in prefix:
            raise ValueError("NSTEP record before HOSTMARKS47 marker")
        # A progress line, error, second marker or other interruption invalidates
        # the block. Never reconstruct evidence by filtering out unknown records.
        profile = host_timings(marker + records, attempts)
        return profile, records.decode("ascii").splitlines(), "HOSTMARKS47"
    profile = nstep_timings(output, attempts)
    records = [line for line in output.splitlines() if line.startswith(b"NSTEP")]
    return profile, [line.decode("ascii") for line in records], None
