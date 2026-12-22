"""Check topology once with admission open. Never certify idle or delivery."""
import re


def open_topology20(host, model, backend, container, gateway, before, after, endpoint):
    readers, proxies = (x | y for x, y in zip(before, after, strict=True))
    if readers & proxies or 0 in readers | proxies or len({backend, container, gateway}) != 3:
        raise ValueError("ambiguous roles")
    local, engine = (backend, 30000), (container, 30000)
    listeners = [0, 0]
    incoming, outgoing = set(), set()
    missing = 0
    for side, table in enumerate((host, model)):
        rows = table.splitlines()
        if not rows or rows[0].split()[:4] != ["sl", "local_address", "rem_address", "st"]:
            raise ValueError("TCP header")
        for line in rows[1:]:
            fields = line.split()
            if len(fields) < 10:
                raise ValueError("short TCP row")
            state = fields[3]
            src, dst = map(endpoint, fields[1:3])
            receiving = src[1] == 30000 if side else src == local
            sending = not side and dst in (local, engine)
            if not (sending or receiving):
                continue
            if not re.fullmatch("[0-9A-Fa-f]{8}:[0-9A-Fa-f]{8}", fields[4]) or not fields[9].isascii() or not fields[9].isdigit():
                raise ValueError("malformed socket")
            inode = int(fields[9])
            if state == "0A":
                if sending or dst != ("0.0.0.0", 0) or not inode:
                    raise ValueError("invalid listener")
                if side and src[0] not in ("0.0.0.0", container):
                    raise ValueError("listener address")
                if not side and inode not in before[1] & after[1]:
                    raise ValueError("listener owner")
                listeners[side] += 1
                continue
            if state == "06":
                continue
            if state not in ("01", "02", "03", "04", "05", "07", "08", "09", "0B", "0C"):
                raise ValueError("socket state")
            if sending:
                role = int(dst == engine)
                if src[0] != (gateway if role else backend) or not src[1] or (dst, src) in outgoing:
                    raise ValueError("sender route")
                if inode in (readers if role else proxies):
                    raise ValueError("wrong sender role")
                missing += int(inode not in before[role] or inode not in after[role])
                outgoing.add((dst, src))
            if receiving:
                if src != (engine if side else local) or dst[0] != (gateway if side else backend) or not dst[1] or (src, dst) in incoming:
                    raise ValueError("receiver route")
                incoming.add((src, dst))
    if listeners != [1, 1]:
        raise ValueError("listeners")
    return dict(unverified=missing, unmatched=len(incoming ^ outgoing), isolated=False)
