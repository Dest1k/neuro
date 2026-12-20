"""Read the three frozen TCG archives. No boot, device or network operations."""
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).parent
LAYERS = "preseal before_slew refusal terminal order lease250 eof early_loss".split()
EXTRA = {1255: ["silent"], 1256: ["silent", "invalid"], 1257: ["late"]}
TTL = 1_300_000_000


def need(expression):
    if not expression:
        raise ValueError("archive invariant")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(n, text):
    lines = text.splitlines()

    def one(pattern):
        found = [m for line in lines if (m := re.fullmatch(pattern, line))]
        need(len(found) == 1)
        return tuple(map(int, found[0].groups()))

    def exact(line, count=1):
        need(lines.count(line) == count)

    exact("TCP cut=1 bytes=65536 exact=1 eof=1 pending=0")
    exact("SPLIT timer_owner=independent relay_pinned=1 initial_ms=700 renew_ms=250")
    exact("CANCEL lease_ns=250000000 persistent=1")
    exact("PROBE BASELINE_OK")
    need(sum(line.startswith("BOUND5_END") for line in lines) == 1)
    exact("BOUND5_END rc=2" if n == 1255 else "BOUND5_END rc=0")
    result = dict(unit=n, admission=False)
    if n in (1255, 1256):
        label = "SILENCE" if n == 1255 else "INVALID"
        trigger, = one(label + r" request=(\d+) manager_running=1")
        exact("STOP qclock=success")
        exact("PINNED first=0 exited=1 signals_from_guard=1")
        exact("RUN restore", 0)
        exact("CLIENT loss_before_timer=0 relay_rc=-1" if n == 1255
              else "CLIENT loss_before_timer=1 relay_rc=38")
        last, due, alarm, after = one(r"SOURCE sample=(\d+) due=(\d+) detect=(\d+) read=(\d+) flags=64 maxerr=16000000")
        seen, bad, start, end = one(r"PROTECT seen=(\d+) rejected=(\d) stale=0 start=(\d+) end=(\d+) raw=\d+ tick=10000 freq=0 state=5")
        gone, age = one(r"LIMIT revoked=0 exit=(\d+) already_gone=0 last_age=(\d+)")
        need(seen >= 10 and bad == (n == 1256) and start == alarm-last and end == age == gone-last)
        need(last < trigger < alarm < gone <= after < last+TTL and due-last == 250_000_000)
        need((alarm >= due) == (n == 1255))
        result.update(detect_ns=start, exit_ns=end, read_upper_ns=after-last)
    if n == 1255:
        exact("Failed to reset failed state of unit qclock.service: Unit qclock.service not loaded.")
        need(not any(x.startswith(("EARLY ", "OPEN_CONFIRMED ", "READBACK ")) for x in lines))
        return dict(result, delivery=None, stopped_at="reset-failed")
    exact("ACCESS revoked=1 removed=1")
    exact("ACCESS delayed_activation=refused absent=1")
    exact("TCP cut=0 bytes=1024 exact=1 eof=1 pending=0")
    exact("SEAL guest_start_refused=2")
    exact("SEAL masked=6 jobs=0 main=0 restarts=0", 2)
    cut, full, span = one(r"OPEN_CONFIRMED first=(\d+) finish=(\d+) interval_ns=(\d+)")
    l, revoked, send, ack, req, reply = one(r"EARLY pid=\d+ phase=1 reason=2 last=(\d+) revoke=(\d+) send=(\d+) ack=(\d+) request=(\d+) response=(\d+)")
    need(cut < l < revoked <= send <= ack < req < reply < full)
    need(reply-req >= 4_200_000_000 and full-revoked < 19_000_000_000 and full-cut == span < 125_000_000_000)
    result.update(delivery="synthetic", recheck_ns=span, late_tcp_ns=reply-req, revoke_to_confirm_ns=full-revoked)
    if n == 1256:
        exact("PROBE UNSPENT_OK write=0 exact=1 synced_claim=0 gpu=0")
        exact("INVALID_END strict=1 unspent=1 retry=0 utc=0 gpu=0")
        start, decision = one(r"READBACK start=(\d+) verdict=(\d+) rc=0 writes=0")
        need(after < start < decision < reply and 1_050_000_000 <= decision-start < TTL)
        return dict(result, unspent_check_ns=decision-start)
    need(n == 1257)
    exact("RUN restore")
    exact("EVENT dispatch=0 effect_exit=0 fourth=0 inner=0 delivered=0")
    exact("RESIDUAL tick=10200 freq=-1966080 no_dispatch=1 retry=0")
    exact("DELAY_END spent=1 writes=0 rate_restored=0 utc=0 gpu=0")
    source, check, expiry, blocked, local = one(r"REFUSE source=(\d+) checked=(\d+) expiry=(\d+) stopped=(\d+) local=(\d+)")
    exit_time, age = one(r"LIMIT revoked=\d exit=(\d+) already_gone=\d last_age=(\d+)")
    begin, first, deadline = one(r"BOUND channel=\d+ child=\d+ frames=1 eof=1 begin=(\d+) first=(\d+) received=\d+ deadline=(\d+)")
    reaped, = one(r"OUTCOME writer_rc=137 reaped=(\d+) end=\d+ full_ns=\d+ blocked=1 expired=0")
    one(r"GUARD cutoff=0 read_done=\d+ spent=1 exact_args=0 syscall_exit=0")
    decision, margin = one(r"EXTERNAL decision=(\d+) age_ns=\d+ margin_ns=(\d+) accepted=0 effects_seen=0")
    need(source == exit_time-age and source+TTL == expiry and local == deadline == begin+TTL)
    need(source < exit_time < begin < first < check < expiry <= blocked <= reaped <= decision < local)
    need(local-decision == margin)
    return dict(result, past_source_ns=blocked-expiry, to_local_ns=local-blocked,
                checked_to_hold_ns=blocked-check, decision_margin_ns=margin)


def components(path):
    """Hash the guest binaries in newc order without unpacking the image."""
    names = {"controller", "supervisor", "writer", "guest-check"}
    found = {}
    with path.open("rb") as f:
        while True:
            h = f.read(110)
            need(len(h) == 110 and h[:6] == b"070701")
            size, length = int(h[54:62], 16), int(h[94:102], 16)
            need(1 <= length <= 4096)
            name = f.read(length)
            need(len(name) == length and name[-1] == 0)
            name = name[:-1].decode().removeprefix("./")
            f.seek((-f.tell()) % 4, 1)
            if name == "TRAILER!!!":
                need(not size and found.keys() == names and not any(f.read()))
                return found
            if name in names:
                need(name not in found and 0 < size < 16_777_216)
                need(int(h[14:22], 16) & 0o170000 == 0o100000)
                data = f.read(size)
                need(len(data) == size)
                found[name] = hashlib.sha256(data).hexdigest()
            else:
                f.seek(size, 1)
            f.seek((-f.tell()) % 4, 1)


def audit(root, item):
    n = item["unit"]
    stem = root/"logs"/f"units{n}"
    for ext in ("files", "inputs", "parts", "log"):
        need(digest(stem.with_suffix("."+ext)) == item[ext])
    image = f"images/units{n}.cpio"
    need(stem.with_suffix(".inputs").read_text().split() == [item["image"], image])
    need(digest(root/image) == item["image"])
    parts = stem.with_suffix(".parts").read_text().splitlines()
    files = stem.with_suffix(".files").read_text().splitlines()
    for folder, names in [(HERE.parent, LAYERS), (HERE, EXTRA[n])]:
        for name in names:
            need(parts.count(f"{digest(folder/(name+'.py'))}  resume12/site/{name}.py") == 1)
    for name, actual in components(root/image).items():
        value, = (p.split()[0] for p in parts if p.endswith("  boundlab/"+name))
        need(files.count(f"{value}  ./{name}") == 1)
        need(value == actual)
    return read(n, stem.with_suffix(".log").read_text())


if __name__ == "__main__":
    records = json.loads((HERE/"archives.json").read_text())
    need([r["unit"] for r in records] == list(EXTRA))
    print(json.dumps([audit(Path(sys.argv[1]), r) for r in records], indent=2))
