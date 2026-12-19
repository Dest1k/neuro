"""Generate one bounded IPv4 admission filter. No command execution."""

import ipaddress
import re


def filter48(tag, front, backend, container, readers, proxy, ttl_ms=125000):
    if not re.fullmatch("[a-z][a-z0-9]{1,29}", tag):
        raise ValueError("table")
    if type(ttl_ms) is not int or not 1 <= ttl_ms <= 125000:
        raise ValueError("lifetime")
    targets = [front, backend, container]
    if len(set(targets)) != 3 or any(
        str(ipaddress.IPv4Address(x)) != x for x in targets
    ):
        raise ValueError("address")

    def cgroup(group):
        if not re.fullmatch(r"[a-z0-9.-]+\.slice/[a-zA-Z0-9._@-]+", group):
            raise ValueError("service group")
        return f'socket cgroupv2 level 2 "{group}"'

    if not readers or len(readers) != len(set(readers)):
        raise ValueError("readers")
    rules = [f"create table ip {tag}"]
    for name, address in zip(("vip", "local4", "engine"), targets, strict=True):
        rules += [
            f"add set ip {tag} {name} {{ type ipv4_addr; flags timeout; timeout {ttl_ms}ms; }}",
            f"add element ip {tag} {name} {{ {address} timeout {ttl_ms}ms }}",
        ]
    for chain, hook, priority in (
        ("clients", "input", -10),
        ("localout", "output", -111),
        ("forwarded", "forward", -10),
    ):
        rules.append(
            f"add chain ip {tag} {chain} {{ type filter hook {hook} priority {priority}; policy accept; }}"
        )
    syn = "tcp dport 30000 tcp flags & (syn | ack) == syn"
    deny = "counter reject with tcp reset"
    for group in readers:
        rules.append(
            f"add rule ip {tag} localout ip daddr @local4 {syn} {cgroup(group)} counter return"
        )
    rules += [
        f"add rule ip {tag} localout ip daddr @engine {syn} {cgroup(proxy)} counter return",
        f"add rule ip {tag} localout ip daddr @local4 {syn} {deny}",
        f"add rule ip {tag} localout ip daddr @engine {syn} {deny}",
        f"add rule ip {tag} clients ip daddr @vip {syn} {deny}",
        f'add rule ip {tag} clients iifname != "lo" ip daddr @local4 {syn} {deny}',
        f"add rule ip {tag} forwarded ip daddr @engine {syn} {deny}",
    ]
    return "\n".join(rules) + "\n"
