"""Offline selector and supervisor tests using the public PAIR8 and READY4 fixtures."""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def main():
    here = Path(__file__).resolve().parent
    original = here.parent / "pair8"
    source = (original / "front.py").read_text() + "\n" + (original / "site.inc").read_text()
    ready4 = runpy.run_path(str(here.parent / "pair8_front" / "assemble.py"))
    build = runpy.run_path(str(here / "assemble.py"))
    site = build["site"](ready4["site"](source))
    sup = (original / "window.py").read_text().split("def supervisor(n):", 1)[1]
    sup = "def supervisor(n):" + sup.split("def post_cmd(", 1)[0]
    sup = build["once"](sup, 'scope["cut_and_drain"](plan,reader)',
                        'scope["cut_and_drain"](plan,reader,read("go")["at"])')
    sup = build["supervisor"](sup)
    with tempfile.TemporaryDirectory() as work:
        path = Path(work)/"fixture.py"
        path.write_text("FIXTURE = True\nSITE=" + repr(site) + "\n" + sup)
        for test in ("test_preselect.py","test_supervisor.py"):
            subprocess.run([sys.executable,"-IBS",here/test,path],check=True)


if __name__ == "__main__":
    main()
