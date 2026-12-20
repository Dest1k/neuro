"""One isolated ACK-delay case. Only transform the copied TCG fixture."""
from pathlib import Path
from hashlib import sha256


def subst(data, old, new):
    if data.count(old) != 1:
        raise SystemExit("unexpected base " + old)
    return data.replace(old, new)


b = Path("boundlab")
here = Path(__file__).resolve().parent
f = b / "fence.c"
if sha256(f.read_bytes()).hexdigest() != "2fc2de38200d172a93172dbb06df2cfa6662dade4754ea635d984e46088f5056":
    raise SystemExit("unexpected fence")
for name in ("identity.h", "reporter.c"):
    (b/name).write_bytes((here/name).read_bytes())
f.write_text(subst(subst(f.read_text(), '#include "fixture.h"', '#include "fixture.h"\n#include "identity.h"'),
                   '    (void)baseline;', '    if(!baseline&&sealed_reporter(p))return 1;'))
runner = b/"run.sh"
runner.write_text(subst(runner.read_text(), 'for f in controller supervisor writer;',
                        'for f in controller supervisor writer reporter;'))
adapter = b/"joint.inc"
hooks = adapter.read_text()
a = hooks.index('    listener=socket(')
z = hooks.index('    printf("ARM', a)
listen = hooks[a:z]
hooks = hooks[:a] + hooks[z:]
hooks = subst(hooks, "static int frozen_owner", "static int proof7[2];\nstatic int frozen_owner")
hooks = subst(hooks, '    int a[2],b[2],ack[2],stop[2];',
              listen + '    CHECK(!pipe2(proof7,O_CLOEXEC));\n    int a[2],b[2],ack[2],stop[2];')
hooks = subst(hooks, '    alarm_child=fork();', r'''    close(proof7[0]);
    int pin=open(ROOT "receipt-pid",O_WRONLY|O_EXCL|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);
    CHECK(pin>=0&&dprintf(pin,"%d\n",opening)>0&&!fsync(pin)&&!close(pin));
    alarm_child=fork();''')
hooks = subst(hooks, '        close(a[1]);', '''        CHECK(!prctl(PR_CAPBSET_DROP,25,0,0,0));
        close(a[1]);''')
a = hooks.index('        /* The guest deliberately')
z = hooks.index('    }\n    close(proof7', a)
hooks = hooks[:a] + r'''        gate("open");
        long long absence=r7_now();
        session7(0);
        long long response=r7_now();
        printf("AUTONOMOUS pid=%d reason=%d last=%lld revoke=%lld absent=%lld reply=%lld\n",
               getpid(),reason,last,now,absence,response);
        CHECK(reason==R7_EXPIRED&&absence>now&&absence-now<19*NS&&response>=absence&&response-t<125*NS);
        close(proof7[1]);close(listener);
        CHECK(dup2(proof7[0],3)==3&&!fcntl(3,F_SETFD,0));
        execl("/reporter","reporter",NULL);_exit(103);
''' + hooks[z:]
adapter.write_text(hooks)
sup = b/"supervisor.c"
s = sup.read_text()
a = s.index('    /* Reap if exited.')
z = s.index('    w.begin=ns(', a)
s = s[:a] + r'''    char id7[32];
    snprintf(id7,sizeof id7,"%d",opening);
    int access_status=0;
    CHECK(waitpid(opening,&access_status,WNOHANG)==0);
    CHECK(sealed_reporter(id7)&&!sealed_reporter("1"));
    printf("REPORTER pid=%d sealed=1 alive=1 ack=held\n",opening);
''' + s[z:]
s = subst(s, '#include "joint.inc"', '#include "joint.inc"\n#include "identity.h"')
s = subst(s,'    CHECK(collected==opening&&WIFEXITED(access_status)&&WEXITSTATUS(access_status)==75);',
          r'''    CHECK(waitpid(opening,&access_status,WNOHANG)==0&&sealed_reporter(id7));
    printf("AFTER pid=%d sealed=1 alive=1 ack=held\n",opening);
    CHECK(write(proof7[1],"R",1)==1&&!close(proof7[1]));
    CHECK(waitpid(opening,&access_status,0)==opening&&WIFEXITED(access_status)&&WEXITSTATUS(access_status)==75);''')
sup.write_text(s)
