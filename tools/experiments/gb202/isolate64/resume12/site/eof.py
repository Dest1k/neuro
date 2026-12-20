"""One-way persistent cancellation. Consume the existing read-only pipe in the supervisor."""
from pathlib import Path
import runpy

once = runpy.run_path(str(Path(__file__).with_name("preseal.py")))["once"]
b = Path("boundlab")
p = b / "joint.inc"
p.write_text(once(p.read_text(), '        CHECK(getppid()>1&&!kill(getppid(),SIGCONT));',
                  '        /* The closing of stop[1] above wakes both readers, even late readers. */'))
p = b / "supervisor.c"
text = once(p.read_text(), r'''    printf("PAUSE clock_stop=%lld\n",r7_now());
    CHECK(!raise(SIGSTOP));
    printf("RESUME clock_cont=%lld\n",r7_now());''',
            r'''    /* Fault fixture: start observing only after the armed source has exited.
       A guard must still see the hangup both before and after the long check. */
    int alarm_status=0;
    int afd=syscall(SYS_pidfd_open,alarm_child,0);
    struct pollfd release={afd,POLLIN,0};
    CHECK(afd>=0&&poll(&release,1,450)==1&&(release.revents&POLLIN)&&!close(afd));
    CHECK(waitpid(alarm_child,&alarm_status,WNOHANG)==alarm_child&&alarm_status==0);
    long long joined=r7_now();
    char reject;
    CHECK(poll(&control,1,0)==1&&control.revents==POLLHUP&&read(brake,&reject,1)==0);
    printf("JOIN alarm_reaped=%lld eof=%lld\n",joined,r7_now());''')
text = once(text, '    CHECK(waitpid(alarm_child,&status,0)==alarm_child&&status==0);',
            r'''    CHECK(poll(&control,1,0)==1&&control.revents==POLLHUP&&read(brake,&reject,1)==0);
    printf("JOIN repeated=%lld\n",r7_now());''')
p.write_text(text)
