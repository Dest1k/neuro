"""Offline regression against the exact bundle with an in-memory transport."""
import ast
from hashlib import sha256
import runpy
from pathlib import Path
import subprocess
import sys


def recorded_veto(path):
    # Exercise the actual exception handler without importing the guest.
    cases = runpy.run_path(str(Path(__file__).with_name("test_intake.py")))
    case = cases["IntakeTest"]()
    case.functions = cases["extract"](path)
    outer = ast.parse(path.read_bytes())
    block = ast.parse("try:\n intake(plan)\nexcept Exception:\n pass")
    block.body[0].handlers = outer.body[-1].body[-1].handlers
    for revoked in (True, False):
        case.setUp()
        case.revoke.return_value = revoked
        case.state["unknown"] = ["private-one", "private-two"]
        records = []
        env = dict(intake=case.intake, plan=case.plan, now=lambda: 1, action="watch",
                   record=lambda k,v: records.append((k, v)), __file__="unit")
        try:
            exec(compile(block, "unit", "exec"), env)
        except SystemExit as exc:
            assert exc.code == 1
        else:
            raise AssertionError("missing refusal")
        (key, saved), = records
        assert key == "fault" and saved["reason"] == "AssertionError"
        assert set(saved) == {"at", "reason", "places", "intake"}
        assert "private" not in repr(saved) and saved["intake"]["revoked"] is revoked
        if revoked:
            assert saved["intake"] == {"revoked": True}
            case.status.assert_not_called()
        else:
            assert saved["intake"]["unknown_count"] == 2
            case.status.assert_called_once_with()
    print("isolated fault record passed for revoke and unknown")


def main(bundle):
    here = Path(__file__).resolve().parent
    old = here.parent / "pair8_observe" / "check.py"
    raw = old.read_bytes()
    assert sha256(raw).hexdigest() == "e1bafdab370c385d84a352be701e73242e7addbda7a78330c25777e9bbf67fd1"
    tests = raw.decode().replace("pair8c/bundle", "pair8g/bundle").replace("READY3", "READY7")
    tests = tests.replace('HERE/"test_parallel.py"', 'HERE.parent/"pair8_observe"/"test_parallel.py"')
    exec(compile(tests, "fixtures", "exec"), dict(__name__="__main__", __file__=str(here / "check.py")))
    for name in ("pair8_front/test_eligible.py", "pair8_front/test_commit.py",
                 "pair8_select/test_preselect.py", "pair8_select/test_supervisor.py",
                 "pair8_transition/test_transition.py", "pair8_intake/test_intake.py"):
        subprocess.run([sys.executable, "-IBS", here.parent / name, bundle / "window.py"], check=True)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    main(Path(sys.argv[3]))
    recorded_veto(Path(sys.argv[3]) / "window.py")
