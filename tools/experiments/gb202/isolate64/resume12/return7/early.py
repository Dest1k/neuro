"""Generate two isolated guests. The opener is sealed before the first restriction."""
from pathlib import Path
import sys


def change(s, before, after):
    if s.count(before) != 1:
        raise SystemExit("incompatible guest source: " + before)
    return s.replace(before, after)


if __name__ == "__main__":
    if sys.argv[1:] not in (["delete"], ["tcp"]):
        raise SystemExit("expected delete or tcp")
    root = Path("boundlab")
    phase = int(sys.argv[1] == "tcp")
    p = root/"identity.h"
    text = change(p.read_text(), "capability-free child cannot change time or send commands",
                  "NET_ADMIN-only guest child has no time or process management access")
    text = text.replace('"/reporter"', '"/supervisor"')
    for mask in ("Prm", "Eff"):
        text = change(text, "Cap" + mask + r":\t0000000000000000", "Cap" + mask + r":\t0000000000001000")
    p.write_text(text.replace("sealed_reporter", "sealed_opener"))
    for name in ("supervisor.c", "fence.c"):
        p = root/name
        text = p.read_text().replace("sealed_reporter", "sealed_opener")
        if name == "supervisor.c":
            text = change(text, '#include "joint.inc"\n#include "identity.h"',
                          '#include "identity.h"\n#include "joint.inc"')
            text = change(text, "    confirm7();", '''    CHECK(!mkdir("/run/r7.revoked",0700));
    confirm7();''')
            text = change(text, '    printf("REPORTER pid=%d sealed=1 alive=1 ack=held\\n",opening);',
                          '    printf("OPENER pid=%d sealed=1 alive=1 pending=1\\n",opening);')
            text = change(text, '    printf("AFTER pid=%d sealed=1 alive=1 ack=held\\n",opening);',
                          '    printf("AFTER pid=%d sealed=1 alive=1 pending=1\\n",opening);')
        p.write_text(text)
    (root/"early.h").write_bytes(Path(__file__).with_name("early.h").read_bytes())
    p = root/"joint.inc"
    text = change(p.read_text(), "static void prearm7(void){",
                  f'#define LATE_TCP {phase}\n#include "early.h"\nstatic void prearm7(void)' + '{')
    a = text.index("        CHECK(!prctl(PR_CAPBSET_DROP")
    z = text.index("    }\n    close(proof7", a)
    text = text[:a] + '''        close(a[1]);close(b[0]);close(b[1]);close(ack[0]);close(stop[0]);close(stop[1]);
        close(proof7[1]);opener7(a[0],ack[1],proof7[0],t);
''' + text[z:]
    text = change(text, "    close(ack[0]);", r'''    close(ack[0]);
    char id[32];snprintf(id,sizeof id,"%d",opening);
    CHECK(sealed_opener(id)&&!sealed_opener("1"));
    printf("EARLY_ARM pid=%d net_admin_only=1 no_new_privs=1 filter=1\n",opening);''')
    p.write_text(text)
