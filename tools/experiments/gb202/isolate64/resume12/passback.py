"""Last part of a slew in the volatile guest. No real clock or service on host."""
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


edit("src/config", "ed66c63f4d9e5b6bbe3f17815ccc41045fac8d46de3128550c59d02e1744b8c6", [
    ("maxslewrate 19970", "maxslewrate 2000"),
    ("maxdrift 0", "maxdrift 100"), ("maxchange 30", "maxchange 1"),
    ("/run/chrony/temporary.drift", "/var/lib/chrony/chrony.drift"),
])
edit("boundlab/qclock.service", "bf46de3b1fda2aad2d17fd567a5be0c207ebfb50e281c5fcfe7ea198dbe04051",
     [("Restart=on-failure", "Restart=no")])
edit("boundlab/controller.c", "c339a4097c01bab7cb0a94689e4606035be40b6bfe5f74056e92dbfdd406101f", [
    ('    if(!strcmp(argv[1],"launch")){', '''    if(!strcmp(argv[1],"stock")){
        NEED(!renameat2(AT_FDCWD,ROOT "next",AT_FDCWD,ROOT "taken",RENAME_NOREPLACE));
        NEED(access("/run/temporary.conf",F_OK)&&errno==ENOENT);
        execl("/run/qstockd","chronyd","-n","-d","-f","/etc/chrony-test.conf","-u","_chrony",NULL);
        return 8;
    }
    if(!strcmp(argv[1],"launch")){'''),
    ('"/qchronyd","chronyd","-n","-d","-f","/etc/chrony-test.conf"',
     '"/qchronyd","chronyd","-n","-d","-f","/run/temporary.conf"'),
    ("x.offset=24.0+", """if(!n){
            int file=open(ROOT "ref",O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
            NEED(file>=0&&dprintf(file,"%lld %lld\\\\n",t0,w0)>0&&!close(file));
        }
        x.offset=0.90+""".replace('if(!n){','if(!n&&access(ROOT "ref",F_OK)){')),
])
edit("boundlab/guest-check", "57752a58df50c7a1c9de40fb358f7e92c28937a186da1b260c920595ef5ad0f0", [
    (' start) ctl start qcontroller.service ;;', ''' start)
  [ ! -e /run/temporary.conf ] && [ -f /run/qual3/permit ] || exit 98
  grep -qx 'maxslewrate 2000' /etc/chrony-test.conf
  /bin/busybox sed -e 's/^maxslewrate 2000$/maxslewrate 19970/' -e 's/^maxdrift 100$/maxdrift 0/' -e 's/^maxchange 1 /maxchange 30 /' -e 's|^driftfile .*|driftfile /run/chrony/temporary.drift|' /etc/chrony-test.conf >/run/temporary.conf
  ctl start qcontroller.service ;;
 ordinary)
  [ ! -e /run/temporary.conf ] && [ -f /run/qual3/next ] || exit 98
  grep -qx 'maxslewrate 2000' /etc/chrony-test.conf
  grep -qx 'maxchange 1 0 0' /etc/chrony-test.conf
  /bin/busybox cp /usr/sbin/chronyd /run/qstockd
  /bin/busybox chmod 755 /run/qstockd
  ctl start qstock.service
  [ -f /run/qual3/taken ] && [ ! -e /run/qual3/next ] || exit 98
  echo 'STOCK one_use=1 cap=2000 runtime_fast=absent'
  ;;
 end)
  ctl stop qstock.service
  [ "$(ctl show qstock.service -p Result --value)" = success ]
  [ "$(ctl show qstock.service -p MainPID --value)" = 0 ]
  [ ! -e /run/temporary.conf ] && [ ! -e /run/qual3/permit ] || exit 98
  echo 'END stock=stopped test_only=1' ;;'''),
    ('  echo "STOP qclock=success"', '''  /bin/busybox rm /run/temporary.conf
  echo "STOP qclock=success"'''),
])
edit("boundlab/run.sh", "434c52632b9bdc0b6803923d53ce3d7060c4b0e2eb3683a74e0f10855fd19d9b", [
    ("fresh|stall|loss|clean)", "fresh|stall)"),
    ('install -m755 "$root/usr/sbin/chronyd" "$root/qchronyd"', '''install -m755 "$root/usr/sbin/chronyd" "$root/qchronyd"
sed -e 's|/run/qual3/permit|/run/qual3/next|' -e 's|/controller launch|/controller stock|' boundlab/qclock.service > "$root/usr/lib/systemd/system/qstock.service"'''),
])
edit("boundlab/writer.c", "f388d9da237cc4d8e702546918df7a5dea5c333aac5503f11ea86750a20c758e", [
    ("ADJ_MICRO|MAIN_MODE", "ADJ_MICRO"), ("RESET_MODE==0x5016", "RESET_MODE==0x1014"),
    ("""x.rate.tick==10200 && x.rate.freq==-30*SCALE && x.flags==STA_UNSYNC
        && x.state==TIME_ERROR && x.maxerr==16000000;""",
     """x.rate.tick==10000 && !x.rate.freq && !x.flags
        && x.state==TIME_OK && x.maxerr>0 && x.maxerr<16000000;"""),
    ("    tx.tick=10000;", "    tx.tick=0;"),
    ("PROBE RETURN_OK rate_write=1", "PROBE RETURN_OK rate_write=0"),
])
edit("boundlab/trace.inc", "a1a4c7cbf0b86b5040f0dda1a038f557921481d537e9f447040f76772a01bf83", [
    ("expected.modes=0x5016;expected.tick=10000;", "expected.modes=0x1014;expected.tick=0;"),
])
ordinary = r"""
static void handover(void){
    char seed[128];
    long long t0,w0;
    CHECK(readbuf(ROOT "ref",seed,sizeof seed)&&sscanf(seed,"%lld %lld",&t0,&w0)==2);
    long long residual=900000000+(ns(CLOCK_MONOTONIC_RAW)-t0)-(ns(CLOCK_REALTIME)-w0);
    printf("HANDOVER remaining_ns=%lld\n",residual);
    CHECK(residual>500000000&&residual<950000000);
    CHECK(!access(ROOT "spent",F_OK)&&claim(ROOT "next"));
    step("ordinary");
    int clk=exact_pid("/run/qstockd","0::/system.slice/qstock.service\n");
    int fd=socket(AF_UNIX,SOCK_DGRAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    CHECK(fd>=0);
    struct sockaddr_un to={.sun_family=AF_UNIX,.sun_path="/run/chrony/iso.sock"};
    long long t=ns(CLOCK_MONOTONIC_RAW),first=0;
    int seen=0,passed=0;
    while(ns(CLOCK_MONOTONIC_RAW)-t<14*NS){
        struct {struct timeval tv;double offset;int pulse,leap,pad,magic;} x={.magic=0x534f434b};
        long long now=ns(CLOCK_MONOTONIC_RAW);
        CHECK(!gettimeofday(&x.tv,NULL));
        x.offset=0.90+((now-t0)-(x.tv.tv_sec*NS+x.tv.tv_usec*1000-w0))/1e9;
        CHECK(x.offset>0.5&&x.offset<0.95);
        if(sendto(fd,&x,sizeof x,0,(void *)&to,sizeof to)==sizeof x)seen++;
        else CHECK(!seen&&(errno==ENOENT||errno==ECONNREFUSED));
        struct timex tx={0};CHECK(adjtimex(&tx)>=0);
        long long k=(tx.tick-10000)*6553600LL+tx.freq;
        printf("NORMAL n=%d tick=%ld freq=%ld scaled=%lld\n",seen,tx.tick,tx.freq,k);
        CHECK(llabs(k)<=2100LL*65536);
        if(k>=1899LL*65536){
            if(!first)first=now;
            if(now-first>2*NS){passed=1;break;}
        }else first=0;
        continuous();usleep(200000);
    }
    CHECK(close(fd)==0&&passed&&seen>=10);
    CHECK(exact_pid("/run/qstockd","0::/system.slice/qstock.service\n")==clk);
    continuous();step("end");continuous();
    puts("PASSBACK active=1 old_verified=0 utc=0 gpu=0");
}
"""
edit("boundlab/supervisor.c", "23d05a9aba568e2a155aefe71f9434535d9fc556aaacd7a98682676f2ad47bc8", [
    ("int main(void){", ordinary+"int main(void){"),
    ("rc==TIME_ERROR&&tx.status==STA_UNSYNC&&tx.maxerror==16000000",
     "rc==TIME_OK&&!tx.status&&tx.maxerror>0&&tx.maxerror<16000000"),
    ("rc==TIME_ERROR && tx.tick==10200 && tx.freq==-30*65536 && tx.status==STA_UNSYNC && tx.maxerror==16000000",
     "rc==TIME_OK && tx.tick==10200 && tx.freq==-30*65536 && !tx.status && tx.maxerror>0 && tx.maxerror<16000000"),
    ('''    if(clean)step("clean");
    else fault(clk,"/qchronyd");''','''    CHECK(!clean&&!loss&&clk>1);
    step("clean");'''),
    ('    if(!clean){usleep(100000);step("pending");}', ''),
    ('    sync_is("orphan",0);', '    sync_is("orphan",1);'),
    ('    finish(expected?0:2);', '''    if(expected&&w.accepted&&!stall)handover();
    finish(expected?0:2);'''),
])
for path, source in updates.items():
    path.write_text(source)
