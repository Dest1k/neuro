"""AUTH2. Isolated TCG guests only, never adjust the host."""
from hashlib import sha256
from pathlib import Path

changes = {}


def edit(name, digest, pairs):
    path = Path(name)
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base " + name)
    source = path.read_text()
    for old, new in pairs:
        if source.count(old) != 1:
            raise SystemExit("unexpected template " + old)
        source = source.replace(old, new)
    changes[path] = source


edit("src/config", "f9e851f3f1168aa9f6ff7d3eadf7b660fd348e15451348fad0fd100ea2f8a7db",
     [("maxslewrate 1899", "maxslewrate 19790")])
edit("boundlab/run.sh", "482df08d758dc41d35a7e82f9cd67d00f9a78918fe2a420598cd5361d51ce94e",
     [("fresh|stall)", "fresh|stall|loss|clean)")])
edit("boundlab/guest-check", "1c6214308ae399f0bd619da3c5deed3650bbf8d89ce05e8d63c17da20d1466ec",
     [(" pending)", """ clean)
  ctl stop qclock.service
  [ "$(ctl show qclock.service -p Result --value)" = success ]
  [ "$(ctl show qclock.service -p MainPID --value)" = 0 ]
  echo "STOP qclock=success"
  ;;
 pending)""")])
edit("boundlab/writer.c", "e8c7f9dea2925aea760c19a9e246bba0e0d47021e7798f0b277dfaab068ea8d1", [
    ("4*llabs(ppm16(r))<=8401*SCALE", "ppm16(r)>=-100*SCALE && ppm16(r)<=20000*SCALE"),
    ("x.rate.tick==10019 && x.rate.freq>=-2*SCALE && x.rate.freq<=2*SCALE",
     "x.rate.tick==10198 && x.rate.freq>=-12*SCALE && x.rate.freq<=-8*SCALE"),
    ("llabs(r-m)*1000000<=r*2101+MS*1000000",
     "(m-r)*1000000<=r*20000+MS*1000000 && (r-m)*1000000<=r*100+MS*1000000"),
    ("continuous(c.t,d.t,true)", "continuous(c.t,d.t,true) && llabs((d.t.mono-c.t.mono)-(d.t.raw-c.t.raw))<MS"),
    ("    delta(\"AUDIT\",a.t,b.t);", """    delta("AUDIT",a.t,b.t);
    REQ(llabs((b.t.mono-a.t.mono)-(b.t.raw-a.t.raw))<MS);"""),
])
measure = r"""
/* Each local timestamp must fit in the measured RAW bracket. */
struct point { long long a,m,w,u,b; };
static struct point point(void){
    continuous();
    struct point p;
    p.a=ns(CLOCK_MONOTONIC_RAW);p.m=ns(CLOCK_MONOTONIC);
    p.w=ns(CLOCK_REALTIME);p.u=ns(CLOCK_BOOTTIME);p.b=ns(CLOCK_MONOTONIC_RAW);
    CHECK(p.b>=p.a&&p.b-p.a<500000);
    return p;
}
static void observe_rate(const char *label,long long duration){
    struct point a=point(),prev=a,b;
    long long lo=INT64_MAX,hi=INT64_MIN;
    int n=0;
    do{
        struct timex tx={0};int rc=adjtimex(&tx);
        long long k=(tx.tick-10000)*6553600LL+tx.freq;
        CHECK(rc==TIME_ERROR&&tx.status==STA_UNSYNC&&tx.maxerror==16000000);
        CHECK(tx.tick==10198&&tx.freq>=-12*65536&&tx.freq<=-8*65536);
        if(k<lo)lo=k;
        if(k>hi)hi=k;
        n++;
        usleep(20000);
        b=point();
        long long dm=b.m-prev.m;
        CHECK(dm>0&&b.a>prev.b&&b.a-prev.b<150000000);
        CHECK(llabs(b.w-prev.w-dm)<3000000&&llabs(b.u-prev.u-dm)<1000000);
        CHECK((b.a-prev.b)*1019788<=dm*1000000&&dm*1000000<=(b.b-prev.a)*1019792);
        prev=b;
    }while(b.a-a.b<duration);
    long long dm=b.m-a.m;
    printf("SLOPE %s n=%d low=%lld high=%lld mono=%lld raw_min=%lld raw_max=%lld wall=%lld boot=%lld\n",
           label,n,lo,hi,dm,b.a-a.b,b.b-a.a,b.w-a.w,b.u-a.u);
    CHECK(llabs(b.w-a.w-dm)<3000000&&llabs(b.u-a.u-dm)<1000000);
    CHECK((b.a-a.b)*1019788<=dm*1000000&&dm*1000000<=(b.b-a.a)*1019792);
}
"""
edit("boundlab/supervisor.c", "8f73a6257c36af78b6a5d560a5c4494e9f2ab6d7a54738265106d8b17cb41b24", [
    ("tx.tick==10019 && tx.freq>=-131072 && tx.freq<=131072",
     "tx.tick==10198 && tx.freq>=-12*65536 && tx.freq<=-8*65536"),
    ("static void slew(void){", measure + "static void slew(void){"),
    ('    CHECK(stall+!!strstr(line," case=fresh ")==1);',
     '''    int loss=!!strstr(line," case=loss "),clean=!!strstr(line," case=clean ");
    CHECK(stall+loss+clean+!!strstr(line," case=fresh ")==1);
    printf("BRANCH clean=%d loss=%d\\n",clean,loss);'''),
    ('    fault(ctl,"/controller");', '''    observe_rate("active",2*NS);
    fault(ctl,"/controller");'''),
    ('''    fault(clk,"/qchronyd");
    long long dead=ns(CLOCK_BOOTTIME);
    usleep(100000);step("pending");''',
     '''    if(loss)observe_rate("no_source",3*NS);
    if(clean)step("clean");
    else fault(clk,"/qchronyd");
    long long dead=ns(CLOCK_BOOTTIME);
    if(!clean){usleep(100000);step("pending");}'''),
    ('    w.begin=ns(CLOCK_BOOTTIME);', '''    if(clean){
        CHECK(!writer("observe",0)&&!writes);
        usleep(1050000);
        CHECK(!writer("observe",0)&&!writes);
        step("verify");sync_is("later",0);continuous();
        puts("CLEAN observation_only=1 writes=0 utc=0 gpu=0");
        finish(0);
    }
    w.begin=ns(CLOCK_BOOTTIME);'''),
])
for path, source in changes.items():
    path.write_text(source)
