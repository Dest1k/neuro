"""Preserve original cancellation if the synthetic clock input fails before injection."""
from pathlib import Path
import runpy

once = runpy.run_path(str(Path(__file__).with_name("preseal.py")))["once"]
p = Path("boundlab/supervisor.c")
text = once(p.read_text(), "    int vanished=ready==1;", r'''    int vanished=ready==1;
    struct stat request_info;
    int before_fault=lstat(ROOT "break",&request_info);
    if(before_fault){
        CHECK(errno==ENOENT);
        if(!vanished){
            int sig=syscall(SYS_pidfd_send_signal,owner,SIGTERM,NULL,0);
            CHECK(!sig||errno==ESRCH);
        }
        printf("PREFAULT rejected=1 terminal_before=%d\n",vanished);
    }else CHECK(S_ISREG(request_info.st_mode)&&request_info.st_uid==0);''')
text = once(text, '    printf("PINNED first=', '''    if(before_fault)finish(2);
    printf("PINNED first=''')
# The source is intentionally lost after stabilization. Avoid hidden automatic
# restart or any retry. Emit timestamps for the independent total path.
text = once(text, '    CHECK(!poll(&control,1,0));',
            '    CHECK(!poll(&control,1,0));\n    printf("CANCEL lease_ns=%lld persistent=1\\n",R7_TTL);')
p.write_text(text)
