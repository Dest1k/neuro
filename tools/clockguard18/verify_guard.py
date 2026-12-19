"""Build the isolated guarded callback from previously verified local inputs."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
if not __debug__ or not sys.flags.isolated or len(sys.argv) != 2:
    raise SystemExit("use python3 -IBS verify_guard.py LOCAL_TIMESYNC_SOURCE_DIR")


def pinned(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(path.name)
    return data.decode()


def once(source, target, replacement):
    if source.count(target) != 1:
        raise ValueError("ambiguous substitution: " + target)
    return source.replace(target, replacement)


def harness():
    code = pinned(Path(sys.argv[1]) / "timesyncd-manager.c",
                  "a02eeedf45a2285c72b75c9f6c9f98f54bf611fdc20d73ef9045f61fc827758f")
    lines = code.splitlines(True)
    select = lambda first, last: "".join(lines[first-1:last])
    stub = pinned(ROOT.parent / "clockrecv16" / "receiver_stub.c",
                  "219649500c8a23b3a721e0ff067d8466e9d005dbf6f78a6fe41886114ac91a1b")
    stub = stub[:stub.index("int main(void)")]
    # Only the offline version is ever compiled. Real endpoint and clock
    # operations are unavailable, including on an error path.
    funcs = select(239,629)
    funcs = once(funcs, "clock_adjtime(CLOCK_REALTIME, &tmx)", "effect_fixture(&tmx)")
    funcs = once(funcs, "/* valid packet */",
                 "if (!before_account(m, &ntpmsg, recv_time)) return -EPERM;")
    funcs = once(funcs, "manager_adjust_poll(m, offset, spike);",
                 'if (spike) { reject("spike"); return -EPERM; }\n'
                 '        manager_adjust_poll(m, offset, spike);')
    funcs = once(funcs, select(570,572),
                 "                r = manager_adjust_clock(m, offset, leap_sec);\n"
                 "                if (r < 0) return r;\n")
    funcs = once(funcs, "if (fabs(offset) < NTP_MAX_ADJUST) {",
                 "guard->constant = guard->jump ? 0 : (long)log2i(m->poll_interval_usec / USEC_PER_SEC) - 4;\n"
                 "        if (fabs(offset) < NTP_MAX_ADJUST) {")
    assert funcs.index("before_account(") < funcs.index("spike = manager_sample_spike_detection") < funcs.index("r = manager_adjust_clock")
    assert "clock_adjtime(" not in funcs
    inserts = select(44,62) + select(70,81) + (ROOT / "guard.inc").read_text() + "static int effect_fixture(struct timex *);\n" + funcs
    return once(stub, "/* INSERT_PINNED_FUNCTIONS */", inserts) + (ROOT / "cases.inc").read_text()


def execute(src, flags, temp):
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TMPDIR": str(temp)}
    def run(*cmd, data=""):
        return subprocess.run(cmd, input=data, text=True, env=env, stdout=subprocess.PIPE,
                              timeout=15, check=True).stdout
    binary = temp / "guard"
    run("cc", "-std=gnu17", "-Wall", "-Wextra", "-Werror", "-fno-fast-math",
        *flags, "-x", "c", "-", "-o", str(binary), "-lm", data=src)
    names = {line.split()[-1].split("@")[0] for line in
             run("nm", "-D", "-u", str(binary)).splitlines() if line.strip()}
    allowed = set("""__assert_fail __errno_location __libc_start_main __cxa_finalize
        __gmon_start__ __stack_chk_fail __printf_chk __fprintf_chk stderr fprintf printf puts
        _ITM_deregisterTMCloneTable _ITM_registerTMCloneTable __popcountdi2
        memcpy memset memcmp strlen strcmp ntohl ntohs htons htonl pow sqrt fabs
        __divti3 __modti3 abort""".split())
    if names - allowed:
        raise ValueError(sorted(names - allowed))
    return run(str(binary)), sorted(names)


def main():
    src = harness()
    modes = [["-O0"], ["-O2"], ["-O2", "-fsanitize=undefined",
                                "-fsanitize-undefined-trap-on-error"]]
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        runs = [execute(src, flags, Path(folder)) for flags in modes]
    assert len({out for out, _ in runs}) == 1
    rows = []
    for line in runs[0][0].splitlines():
        name, reason, trace, account, spent = line.split()
        rows.append(dict(case=name, reason=reason, trace=trace, counted=int(account), spent=int(spent)))
    assert len(rows) == len({row["case"] for row in rows}) and len(rows) >= 90
    for row in rows:
        success = row["reason"] == "ok"
        assert bool(row["counted"]) == success
        assert (row["trace"] in ("JMB", "SMB")) == success
        if row["trace"] != "-":
            assert row["spent"] == 1
        if not success:
            assert row["trace"] == ("J" if row["reason"] == "effect_error" else "-")
    print(json.dumps(dict(stage="CLOCKGUARD18", live=False, runs=modes,
                          cases=len(rows), source_sha256=hashlib.sha256(src.encode()).hexdigest(),
                          imports=sorted(set.union(*(set(x) for _,x in runs))), rows=rows),
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
