"""Inject controller loss or lease expiry in the TCG fixture, never on a host."""
from hashlib import sha256
from pathlib import Path

updates = {}


def edit(name, digest, pairs):
    path = Path(name)
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base " + name)
    source = path.read_text()
    for old, new in pairs:
        if source.count(old) != 1:
            raise SystemExit("unexpected template " + old)
        source = source.replace(old, new)
    updates[path] = source


edit("boundlab/controller.c", "b704657823580601e300d0ce2d5e4b4e0c147864a7385bfd4d1870435cf7d3f7",
     [("x.offset=0.90+", "x.offset=24.0+")])
edit("boundlab/run.sh", "9ddc57ec9bf98b8f42f152edc8d7adbdd4c73ea60d1b86107597a83d0fb4d1f6",
     [("fresh|stall)", "loss|expiry|boot)")])
edit("boundlab/guest-check", "398ea942ca06e3544938b473554f9e0e9e2e47b9038570b5b6cfc4af3fa5409b", [
    (" start)", ''' boot)
  [ ! -e /run/temporary.conf ] && [ ! -e /run/qual3/permit ] || exit 98
  grep -qx 'maxslewrate 2000' /etc/chrony-test.conf
  ctl start qclock.service
  [ "$(ctl show qclock.service -p MainPID --value)" = 0 ]
  [ "$(ctl show qclock.service -p ConditionResult --value)" = no ]
  [ ! -e /run/qual3/used ] && [ ! -e /run/temporary.conf ] || exit 98
  echo 'BOOT normal_cap=2000 predicate=closed fast_pid=0 runtime_fast=absent'
  ;;
 start)''')])
guard = r"""
#include <poll.h>
/* Finite test lease, prearmed before the injected controller failure.
   The parent cannot trigger the brake by waiting for a receipt. */
static void loss_test(int ctl,int clk,int stop){
    int src=syscall(SYS_pidfd_open,ctl,0),client=syscall(SYS_pidfd_open,clk,0);
    CHECK(src>=0&&client>=0);
    CHECK(ctl==exact_pid("/controller","0::/system.slice/qcontroller.service\n"));
    CHECK(clk==exact_pid("/qchronyd","0::/system.slice/qclock.service\n"));
    int t=timerfd_create(CLOCK_BOOTTIME,TFD_CLOEXEC|TFD_NONBLOCK);
    int link[2];CHECK(t>=0&&!pipe2(link,O_CLOEXEC));
    long long t0=ns(CLOCK_BOOTTIME),r0=ns(CLOCK_MONOTONIC_RAW);
    struct itimerspec expiry={0};expiry.it_value.tv_nsec=700000000;
    CHECK(!timerfd_settime(t,0,&expiry,NULL));
    pid_t guard=fork();CHECK(guard>=0);
    if(!guard){
        struct pollfd f[2]={{src,POLLIN,0},{t,POLLIN,0}};
        CHECK(!close(link[0])&&write(link[1],"A",1)==1&&!close(link[1]));
        CHECK(poll(f,2,1000)>0);
        long long start=ns(CLOCK_BOOTTIME);
        CHECK(!syscall(SYS_pidfd_send_signal,client,SIGTERM,NULL,0));
        struct pollfd gone={client,POLLIN,0};
        CHECK(poll(&gone,1,450)==1&&gone.revents&POLLIN);
        long long stopped=ns(CLOCK_BOOTTIME),raw=ns(CLOCK_MONOTONIC_RAW);
        struct timex tx={0};int rc=adjtimex(&tx);
        printf("BRAKE loss=%d expiry=%d start=%lld end=%lld raw=%lld tick=%ld freq=%ld state=%d\n",
               !!(f[0].revents&POLLIN),!!(f[1].revents&POLLIN),start-t0,stopped-t0,raw-r0,tx.tick,tx.freq,rc);
        CHECK((stop?f[1]:f[0]).revents&POLLIN);
        CHECK(start>=t0&&stopped>start&&stopped-t0<1300000000&&raw-r0<1300000000);
        CHECK(rc==TIME_ERROR&&tx.tick==10000&&!tx.freq&&tx.status==STA_UNSYNC&&tx.maxerror==16000000);
        _exit(0);
    }
    char ready;
    CHECK(!close(link[1])&&read(link[0],&ready,1)==1&&ready=='A'&&!close(link[0]));
    if(stop)CHECK(!syscall(SYS_pidfd_send_signal,src,SIGSTOP,NULL,0));
    else fault(ctl,"/controller");
    int status;
    CHECK(waitpid(guard,&status,0)==guard&&status==0);
    if(stop)fault(ctl,"/controller");
    CHECK(!close(client)&&!close(src)&&!close(t));
    continuous();
}
"""
edit("boundlab/supervisor.c", "5fd6fcd08df6585c8ff67d35565764e532a675a5fd2d490b10550e829fb17d8a", [
    ("int main(void){", guard + "int main(void){"),
    ('int loss=!!strstr(line," case=loss "),clean=!!strstr(line," case=clean ");',
     '''int loss=!!strstr(line," case=loss "),stop=!!strstr(line," case=expiry ");
    int boot=!!strstr(line," case=boot "),clean=1;'''),
    ('CHECK(stall+loss+clean+!!strstr(line," case=fresh ")==1);',
     'CHECK(!stall&&loss+stop+boot==1);'),
    ('    CHECK(!unlink(ROOT "before")&&claim(ROOT "permit"));',
     '''    if(boot){step("boot");CHECK(!writer("observe",0)&&!writes);finish(0);}
    CHECK(!unlink(ROOT "before")&&claim(ROOT "permit"));'''),
    ("rc==TIME_OK&&!tx.status&&tx.maxerror>0&&tx.maxerror<16000000",
     "rc==TIME_ERROR&&tx.status==STA_UNSYNC&&tx.maxerror==16000000"),
    ("rc==TIME_OK && tx.tick==10200 && tx.freq==-30*65536 && !tx.status && tx.maxerror>0 && tx.maxerror<16000000",
     "rc==TIME_ERROR && tx.tick==10200 && tx.freq==-30*65536 && tx.status==STA_UNSYNC && tx.maxerror==16000000"),
    ('''    fault(ctl,"/controller");
    puts("LOSS controller=gone");
    if(loss)observe_rate("no_source",3*NS);
    CHECK(!clean&&!loss&&clk>1);''',
     '''    loss_test(ctl,clk,stop);'''),
    ('    sync_is("orphan",1);', '    sync_is("orphan",0);'),
])
for path, source in updates.items():
    path.write_text(source)
