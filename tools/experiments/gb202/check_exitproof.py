"""Exercise PAIR2 finish/resume with synthetic data and the pinned offline fixture.

Run with python3 -IBS and a single argument, the directory of the original
offline fixture. Only the four checked modules are copied. The fixture and
all synthetic plans run in temporary directories, without a controller.
"""

from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path
import sys
import tempfile

MODULES = {
    "analyze_gb202_probe.py": "82e8d6bd9d9e6d24b666f32141890bd14461b2618a1d7b378c44ba7b3a97630b",
    "check_portions.py": "fd413220585045e5b5c875ac7cdde7f9d82fb124e21029fbe841f0a0c2019211",
    "portions.py": "fa87209f3a53cbfbd6385e0ba4353c186bfb78bcde3fc1ab938bd316baec4af1",
    "test_analyze_gb202_probe.py": "797fcb7605d67272e332a0982d217606d23777b00f0b08f59b7b6ae4b81321e7",
}


def denied(op, error, why):
    try:
        op()
    except error as exc:
        if why and str(exc) != why:
            raise
    else:
        raise AssertionError("unexpected transition")


def case(fixture, label, expected, **change):
    make, p = fixture.make, fixture.p
    with tempfile.TemporaryDirectory() as root:
        path = Path(root)
        plan1, v1, _, _ = make(1, p.ORDER[0])
        p.reserve(path, [], plan1)
        empty = replace(
            v1, never_started=True, rc=None, pidfd_exit=False, observed=0, stdout_sha=p.sha(b"")
        )
        denied(lambda: p.finish(path, plan1, empty, b"", b""), ValueError, "incomplete")
        first = p.finish(path, plan1, replace(empty, demand=True), b"", b"")
        assert p.resume(path, [first])[1] == p.ORDER
        plan, ev, raw, rows = make(2, p.ORDER[0], first)
        assert len(rows) == 46 and rows[-1]["type"] == "complete"
        p.reserve(path, [first], plan)
        snap = {f.name: f.read_bytes() for f in path.iterdir()}
        ev = replace(ev, **change)

        def finish():
            return p.finish(path, plan, ev, raw, b"")

        if expected in ("discarded", "completed"):
            digest = finish()
            record = p.read_row(path / "0002.terminal")
            assert record["state"] == expected
            assert ("report" in record) == (expected == "completed")
            denied(
                lambda: p.resume(path, [first]), ValueError, "unresolved intent or unexpected entry"
            )
            denied(finish, FileExistsError, None)
            assert p.resume(path, [first, digest])[1] == p.ORDER[int(expected == "completed") :]
        else:
            denied(finish, ValueError, expected)
            denied(
                lambda: p.resume(path, [first]), ValueError, "unresolved intent or unexpected entry"
            )
            for candidate in (plan, replace(plan, issue=3, event_sha=p.sha(b"new"))):
                denied(
                    lambda: p.reserve(path, [first], candidate),
                    ValueError,
                    "unresolved intent or unexpected entry",
                )
            assert snap == {f.name: f.read_bytes() for f in path.iterdir()}
        print(label, expected)


def run(fixture):

    check = partial(case, fixture)
    for key in ("none", "demand", "revoked"):
        check(
            "lost_exit_" + key,
            "return unconfirmed",
            pidfd_exit=None,
            rc=None,
            end_ns=None,
            clear_ns=None,
            observation_complete=False,
            demand=key == "demand",
            revoked=key == "revoked",
        )
    check("zero_without_exit", "return unconfirmed", pidfd_exit=False)
    check("service_code_without_exit", "return unconfirmed", pidfd_exit=False, rc=82, revoked=True)
    check(
        "false_no_start",
        "return unconfirmed",
        never_started=True,
        pidfd_exit=False,
        rc=None,
        observed=0,
        demand=True,
    )
    check("exit_without_status", "exit", rc=None)
    check("exit_with_gap", "incomplete", observation_complete=False)
    check("discard_without_return", "return unconfirmed", returned=False, revoked=True)
    check(
        "discard_after_exit",
        "discarded",
        demand=True,
        rc=None,
        end_ns=None,
        observation_complete=False,
    )
    check("revoked_after_exit", "discarded", revoked=True, rc=0)
    check("accepted", "completed")


def main():
    if not (__debug__ and sys.flags.isolated and sys.flags.no_site and len(sys.argv) == 2):
        raise SystemExit("usage: python3 -IBS check_exitproof.py FIXTURE_DIRECTORY")
    source = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as work:
        modules = Path(work) / "fixture"
        modules.mkdir()
        for name, digest in MODULES.items():
            raw = (source / name).read_bytes()
            if sha256(raw).hexdigest() != digest:
                raise SystemExit(f"unexpected fixture version: {name}")
            (modules / name).write_bytes(raw)
        sys.path.insert(0, str(modules))
        import check_portions

        run(check_portions)


if __name__ == "__main__":
    main()
