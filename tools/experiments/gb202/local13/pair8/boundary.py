"""Supplement the reviewed DRAIN48 admission filter for one bounded window."""
import ipaddress
import re


def boundary(standard, tag, peers, monitor):
    # No user exception on the VIP. All new SYNs are rejected before the
    # established-response exceptions, including SYNs from a reused tuple.
    if not re.fullmatch(r"solmaintp8[a-f0-9]{12}",tag):
        raise ValueError("table")
    if not re.fullmatch(r"user\.slice/user-64123\.slice/session-[1-9][0-9]*\.scope",monitor):
        raise ValueError("collector")
    if len(peers) > 32:
        raise ValueError("fanout")
    prefix = "add rule ip "+tag
    local = prefix+" localout ip daddr @local4 tcp dport 30000 "
    marker = local+"tcp flags & (syn | ack) == syn counter reject with tcp reset\n"
    assert standard.count(marker) == 1
    # Only the single preflight-pinned monitoring scope. No UID-wide grant.
    rule = local+f'socket cgroupv2 level 3 "{monitor}" counter return\n'
    rules = standard.replace(marker,rule+marker)
    vip = prefix+" clients ip daddr @vip tcp dport 30000 "
    assert vip+"tcp flags & (syn | ack) == syn counter reject with tcp reset\n" in rules
    for host,port in sorted(peers):
        assert str(ipaddress.IPv4Address(host)) == host and type(port) is int and 0 < port < 65536
        rules += vip+f"ip saddr {host} tcp sport {port} ct state established counter return\n"
    return rules+vip+"counter drop\n"


def trial_reader(tag, n):
    assert re.fullmatch("bc55-[a-f0-9]{24}",n) and tag == "solmaintp8"+n[5:17]
    return (f"insert rule ip {tag} localout ip daddr @local4 tcp dport 30000 "
            f'socket cgroupv2 level 2 "system.slice/example-trial-{n}.service" counter return\n')
