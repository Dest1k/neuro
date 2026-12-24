# SPDX-License-Identifier: MIT
"""Offline candidate for the service-record pass of the pinned B64 reader.

The audit still needs the *entire* original output for progress, captured
prefixes, byte offsets and checked_read. Never pass this projection to them.
"""
import re

READER_SHA256 = "baf05abf01b79a11467499499ac00e3b00f1c4e73330cf90f93500850f483592"
_MARKER = re.compile(b"N(?:PIPE|DRAIN|RESUME)")


def service_input(output):
    """Preserve all lines inspected by fleet_drain._record_bytes, in order."""
    if type(output) is not bytes:
        raise ValueError("expected an immutable byte snapshot")
    # bytes.splitlines also recognizes CR and CRLF. Avoid normalization.
    if b"\r" in output:
        return output
    parts = []
    end = 0
    # Keep temporary storage bounded on dense logs, using the original
    # parser on the original input once this sparse path is unhelpful.
    limit = min(4096, 32 + len(output) // 256)
    while True:
        marker = _MARKER.search(output, end)
        if marker is None:
            return b"".join(parts)
        if len(parts) == limit:
            return output
        start = output.rfind(b"\n", end, marker.start()) + 1
        if start == 0:
            start = end
        stop = output.find(b"\n", marker.end())
        # The incomplete final line must still fail any mandatory LF check.
        end = len(output) if stop == -1 else stop + 1
        parts.append(output[start:end])


def service_reader(reader, data, *args, **kwargs):
    return reader(service_input(data), *args, **kwargs)


def worker(source, reader):
    """Compose the isolated B64 candidate in memory. Never stage or launch."""
    from inspect import getsource
    from tools.experiments.gb202.window238 import pair329, session

    session._pin(source, pair329.WORKER)
    session._pin(reader, READER_SHA256)
    body = (f"_MARKER = re.compile({_MARKER.pattern!r})\n\n\n"
            + getsource(service_input) + "\n\n" + getsource(service_reader))
    source = session._once(source, 'class Meter326:', body + '\n\nclass Meter326:')
    # Only the local function table of the metered audit changes. The
    # untouched service parser still validates every selected record. Tag 4
    # includes selection. Never substitute the projected bytes for _read_output.
    wrap = '            ns[name] = partial(self.call, tag, ns[name])'
    source = session._once(source, wrap,
                           """            if name == '_record_bytes':
                ns[name] = partial(service_reader, ns[name])
""" + wrap)
    compile(source, "<offline select336>", "exec", dont_inherit=True)
    return source
