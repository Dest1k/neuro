"""In the SIGKILL-only guest scenario test the pinned process exit, not ESRCH."""
from pathlib import Path
import runpy

once = runpy.run_path(str(Path(__file__).with_name("preseal.py")))["once"]
p = Path("boundlab/supervisor.c")
text = once(p.read_text(), '''    int sig=syscall(SYS_pidfd_send_signal,owner,SIGTERM,NULL,0);
    int vanished=sig<0&&errno==ESRCH;''', '''    /* The harness sends the sole SIGKILL to the verified process.
       A readable pidfd proves exit even when the init process has not reaped it. */
    CHECK(frozen_owner);
    struct pollfd marker={owner,POLLIN,0};
    int ready=poll(&marker,1,0);
    CHECK(ready==0||(ready==1&&(marker.revents&POLLIN)));
    int vanished=ready==1;''')
text = once(text, "    CHECK(!sig||vanished);\n", "")
text = once(text, "    CHECK(poll(&gone,1,450)==1&&gone.revents&POLLIN);",
            r'''    CHECK(poll(&gone,1,450)==1&&(gone.revents&POLLIN)&&!(gone.revents&(POLLNVAL|POLLERR)));
    printf("PINNED first=%d exited=1 signals_from_guard=0\n",vanished);''')
text = once(text, "CHECK(vanished&&((bad&&relay_rc==41)", "CHECK((gone.revents&POLLIN)&&((bad&&relay_rc==41)")
p.write_text(text)
