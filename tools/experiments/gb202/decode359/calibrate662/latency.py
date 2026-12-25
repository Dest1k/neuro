"""Read the two diagnostic records after D/EOF/E and process exit."""
import os
import re
import stat


def decode(data, generation, setup, compute):
    if (not re.fullmatch(r"[a-f0-9]{32}", generation) or not data.endswith(b"\n")
            or data.count(b"NPANEL") != 1 or data.count(b"NLAT") != 1):
        raise ValueError("missing, truncated or duplicate latency records")
    lines = data.split(b"\n")
    panel, = [l for l in lines if l.startswith(b"NPANEL1 ")]
    latency, = [l for l in lines if l.startswith(b"NLAT661 ")]
    prefix = b"NLAT661 " + generation.encode() + b" "
    if (not latency.startswith(prefix) or data.index(panel) >= data.find(b"NREADY1 ")
            or data.index(latency) <= data.rfind(b"NDRAIN2 ") or b"NDRAIN2 " not in data):
        raise ValueError("foreign or out-of-order latency records")

    def fields(row, count):
        parts = row.split(b" ")
        if len(parts) != count or not all(re.fullmatch(rb"0|[1-9]\d{0,18}", p) for p in parts):
            raise ValueError("invalid latency fields")
        return tuple(map(int, parts))

    prep = fields(panel[len(b"NPANEL1 "):], 3)
    host = fields(latency[len(prefix):], 7)
    before, submit, wait, tail, total, enqueue, copy = host
    if not (0 < sum(prep) <= setup and before+submit+wait+tail == total
            and 0 < total <= compute and enqueue+copy <= submit):
        raise ValueError("inconsistent latency budget")
    names = ("attributes", "pack", "upload_sync", "setup", "issue", "explicit_wait",
             "tail", "total", "panel_in_issue", "index_copy_in_issue")
    return dict(zip(names, prep + host, strict=True))


def after_exit(writer, timing):
    with os.fdopen(os.open(writer.log, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_size == writer.offset <= 16*1024**2):
            raise ValueError("unbound private output")
        data = f.read(info.st_size + 1)
        if len(data) != info.st_size:
            raise ValueError("output changed after exit")
    return decode(data, writer.gen, timing["ready_ns"] - timing["warm_ns"],
                  timing["done_ns"] - timing["submit_ns"])
