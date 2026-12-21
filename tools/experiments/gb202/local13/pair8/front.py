"""One-request plaintext gateway only. Parse a complete ss -atnpeiOH snapshot."""
from ipaddress import IPv4Address
import re


def _need(ok):
    if not ok:
        raise ValueError("unverified gateway connection")


def _ip(value):
    try:
        addr = IPv4Address(value)
    except ValueError:
        raise ValueError("invalid gateway address") from None
    _need(str(addr) == value and not addr.is_unspecified and not addr.is_multicast)
    return value


def _number(text, maximum=(1 << 64)-1):
    _need(re.fullmatch(r"0|[1-9][0-9]{0,19}",text) and int(text) <= maximum)
    return int(text)


def _field(fields, key, optional=False):
    values = [s[len(key)+1:] for s in fields if s.startswith(key+":")]
    if optional and not values:
        return None
    _need(len(values) == 1)
    return values[0]


def front(raw, address, pid):
    """Return accepted peers only. Other concrete local addresses are audited separately."""
    return _snapshot(raw,address,pid,None)


def during(raw, address, pid, prior):
    """Track only the preceding snapshot with external continuous accept monitoring.

    A kernel-owned tail remains pending. Require a final empty front and tcp28.
    """
    _need(type(prior) is dict)
    return _snapshot(raw,address,pid,prior)


def _snapshot(raw, address, pid, prior):
    _need(type(raw) is str and type(address) is str and type(pid) is int and pid > 0)
    _ip(address)
    peers, inodes, cookies, listening = {}, set(), set(), False
    for line in raw.splitlines():
        cols = line.split()
        _need(len(cols) >= 5)
        state, rx, tx, local, remote = cols[:5]
        host, _, port = local.rpartition(":")
        _need(port == "30000")
        if _ip(host) != address:
            continue
        r, w = _number(rx), _number(tx)
        if state == "TIME-WAIT":
            _need(r == w == 0)
            continue
        closing = state in ("FIN-WAIT-1","FIN-WAIT-2","CLOSING","LAST-ACK")
        # CLOSE-WAIT only shuts down the receive half. Its writer must still
        # be the verified handler and satisfy the ordinary response checks.
        _need(state in ("LISTEN","ESTAB") or
              (prior is not None and (closing or state == "CLOSE-WAIT")))
        if state != "LISTEN":
            host, _, port = remote.rpartition(":")
            peer = _ip(host), _number(port,65535)
            _need(peer[1] > 0 and peer not in peers and (prior is None or peer in prior))
        fields = cols[5:]
        owner = _field(fields,"users",closing)
        if owner is not None:
            match = re.fullmatch(r'\(\("[^"]+",pid=([0-9]+),fd=[0-9]+\)\)',owner)
            _need(match and _number(match[1]) == pid)
        ino = _field(fields,"ino",closing)
        inode = _number(ino) if ino is not None else 0
        cookie = _field(fields,"sk",closing)
        if cookie is not None:
            _need(re.fullmatch("[0-9a-f]{1,16}",cookie) and 0 < int(cookie,16) < (1 << 64)-1)
            cookie = format(int(cookie,16),"x")
        if closing:
            old_ino, old_cookie = prior[peer]
            _need(inode in (0,old_ino) and cookie in (None,old_cookie))
            inode, cookie = old_ino, old_cookie
        _need(inode > 0 and inode not in inodes and cookie not in cookies)
        inodes.add(inode)
        cookies.add(cookie)
        if state == "LISTEN":
            _need(not listening and r == 0 and w > 0 and remote == "0.0.0.0:*")
            listening = True
            continue
        _need(prior is None or prior[peer] == (inode,cookie))
        peers[peer] = inode, cookie
        if closing:
            continue
        # 100 Continue proves accepted headers on this pinned handler.
        # Neither it nor a TCP ACK proves completion or delivery.
        sent, received, acked = (_number(_field(fields,k)) for k in
                                 ("bytes_sent","bytes_received","bytes_acked"))
        _need(received > 0 and 0 < acked <= sent)
    _need(listening)
    return peers


def retained(before, after):
    """Only snapshots returned by front. A closed socket may disappear."""
    return (type(before) is dict and type(after) is dict
            and all(k in before and before[k] == v for k,v in after.items()))
