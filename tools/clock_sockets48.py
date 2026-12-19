"""Evaluate paired service sockets in a pair of IPv4 namespaces."""

import ipaddress
import re


def _endpoint48(field):
    if not re.fullmatch(r"[a-fA-F0-9]{8}:[a-fA-F0-9]{4}", field):
        raise ValueError("malformed IPv4 socket")
    host, port = field.split(":")
    return str(ipaddress.IPv4Address(bytes.fromhex(host)[::-1])), int(port, 16)


def socket_pairs48(host_table, model_table, backend, container, readers, proxies):
    """Match both directions in two Linux IPv4 TCP tables on a little-endian VM.

    Readers and proxies contain live socket inodes from distinct approved
    service groups. A miss is inconclusive. The caller must independently
    verify topology, the front door, service identity and application idleness.
    """
    if backend == container or readers & proxies or 0 in readers or 0 in proxies:
        raise ValueError("ambiguous roles")
    local, engine = (backend, 30000), (container, 30000)
    listeners = [0, 0]
    outbound, inbound = set(), set()
    for side, table in enumerate((host_table, model_table)):
        rows = table.splitlines()
        if not rows or rows[0].split()[:4] != [
            "sl",
            "local_address",
            "rem_address",
            "st",
        ]:
            raise ValueError("TCP header")
        for line in rows[1:]:
            cols = line.split()
            if len(cols) < 10:
                raise ValueError("short TCP row")
            state = cols[3]
            if state == "06":
                continue
            src, dst = _endpoint48(cols[1]), _endpoint48(cols[2])
            receiving = src[1] == 30000 if side else src == local
            sending = not side and dst in (local, engine)
            if not (sending or receiving):
                continue
            if int(cols[4].split(":")[1], 16):
                return "receive-queue"
            if state == "0A" and receiving:
                if side and src[0] not in ("0.0.0.0", container):
                    return "listener-address"
                listeners[side] += 1
                continue
            if state != "01":
                return "transition"
            if int(cols[4].split(":")[0], 16):
                return "send-queue"
            inode = int(cols[9])
            if not inode:
                return "unowned"
            if sending:
                if inode not in (readers if dst == local else proxies):
                    return "sender"
                if (dst, src) in outbound:
                    return "duplicate"
                outbound.add((dst, src))
            if receiving:
                if (src, dst) in inbound:
                    return "duplicate"
                inbound.add((src, dst))
    if listeners != [1, 1]:
        return "listeners"
    return "paired" if outbound == inbound else "unmatched"


def paired_window48(sample, now_ns):
    """Bound a passive observation. An incomplete reading resets the streak."""
    begin = now_ns()
    run = 0
    history = []
    for _ in range(8):
        if now_ns() - begin >= 250_000_000:
            break
        status = sample()
        elapsed = now_ns() - begin
        history.append((status, elapsed))
        if not 0 <= elapsed < 250_000_000:
            break
        run = run + 1 if status == "paired" else 0
        if run == 2:
            return True, history
    return False, history


def service_inodes48(proc, cgroups, groups, proxy):
    """Read only socket identities attributed to the supplied service groups."""
    found = set()
    for group in groups:
        if not re.fullmatch(r"[a-z0-9.-]+\.slice/[a-zA-Z0-9._@-]+", group):
            raise ValueError("invalid group")
        for pid in (cgroups / group / "cgroup.procs").read_text().split():
            if not pid.isdecimal():
                raise ValueError("invalid pid")
            process = proc / pid
            try:
                if proxy and (process / "comm").read_text().strip() != "docker-proxy":
                    continue
                mine = set()
                for fd in (process / "fd").iterdir():
                    try:
                        link = str(fd.readlink())
                    except FileNotFoundError:
                        continue
                    match = re.fullmatch(r"socket:\[(\d+)\]", link)
                    if match:
                        mine.add(int(match[1]))
                if (process / "cgroup").read_text().strip() != "0::/" + group:
                    raise ValueError("process changed group")
                found.update(mine)
            except (FileNotFoundError, ProcessLookupError):
                continue
    return found


def observe_pairs48(proc, cgroups, model_pid, backend, container, readers, proxy):
    """Sample the two tables between two observations of authorized owners."""
    if not str(model_pid).isdecimal():
        raise ValueError("invalid model pid")
    allowed = service_inodes48(proc, cgroups, readers, False)
    bridge = service_inodes48(proc, cgroups, [proxy], True)
    host_table = (proc / "net/tcp").read_text()
    model_table = (proc / str(model_pid) / "net/tcp").read_text()
    allowed.intersection_update(service_inodes48(proc, cgroups, readers, False))
    bridge.intersection_update(service_inodes48(proc, cgroups, [proxy], True))
    return socket_pairs48(host_table, model_table, backend, container, allowed, bridge)
