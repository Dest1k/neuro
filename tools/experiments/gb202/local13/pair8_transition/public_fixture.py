"""Test the new selector with both suites and a synthetic clock."""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def replay(path, site, expect_stop):
    """One transition, one pending response, then one confirmed response."""
    path.write_text("FIXTURE = True\nSITE=" + repr(site) + "\n")
    suite = runpy.run_path(str(Path(__file__).with_name("test_transition.py")))
    f = suite["f"]
    functions = suite["fixture"]["extract"](path)
    stops = 0
    for state in suite["STATES"]:
        case = suite["TransitionTest"]()
        case.functions = functions
        obs = f.Observation(f.view(suite["transition"](state)), f.view(f.RECEIVED),
                            f.view(f.OK), read_ns=175_000_000)
        try:
            rows = case.choose(obs)
        except ValueError:
            assert expect_stop and obs.reads == 1
            stops += 1
        else:
            assert not expect_stop and obs.reads == 3 and rows[-1] == [725_000_000, 1, 0]
            assert rows[0][-1] == {state: 1}
    print("first-read stops", stops, "strict third reads", len(suite["STATES"]) - stops)


def main():
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    here = Path(__file__).resolve().parent
    original = here.parent / "pair8"
    source = (original / "front.py").read_text() + "\n" + (original / "site.inc").read_text()
    ready4, ready5, ready6 = (runpy.run_path(str(here.parent / sub / "assemble.py"))
                              for sub in ("pair8_front", "pair8_select", "pair8_transition"))
    old = ready5["site"](ready4["site"](source))
    updated = ready6["site"](old)
    assert old.split("def preselect(")[0] == updated.split("def preselect(")[0]
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "fixture.py"
        replay(path, old, True)
        replay(path, updated, False)
        for test in (here.parent / "pair8_select" / "test_preselect.py", here / "test_transition.py"):
            subprocess.run([sys.executable, "-IBS", test, path], check=True)


if __name__ == "__main__":
    main()
