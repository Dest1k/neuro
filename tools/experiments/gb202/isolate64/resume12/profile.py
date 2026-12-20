"""Transform a fresh CLOCKBOUND5 build in a private, disposable guest tree."""
import hashlib
import pathlib
import sys

root = pathlib.Path.cwd()
guest = root / 'boundlab'
def check(cond):
    if not cond:
        raise SystemExit('unexpected input')
check(sys.flags.isolated and guest.resolve() == guest and (root / 'bound5').is_dir())
for line in (root / 'bound5/assembled.sha256').read_text().splitlines():
    sha, name = line.split()
    path = root / name
    check(path.resolve() == path and path.is_relative_to(guest))
    check(hashlib.sha256(path.read_bytes()).hexdigest() == sha)


def edit(file, pairs):
    path = guest / file
    text = path.read_text()
    for old, new in pairs:
        check(text.count(old) == 1)
        text = text.replace(old, new)
    path.write_text(text)


edit('writer.c', [
    ('ADJ_MAXERROR|ADJ_NANO|MAIN_MODE', 'ADJ_MAXERROR|ADJ_MICRO|MAIN_MODE'),
    ('RESET_MODE==0x6016 && (STA_NANO|STA_UNSYNC)==0x2040',
     'RESET_MODE==0x5016 && STA_UNSYNC==0x40'),
    ('x.flags==0x2040', 'x.flags==STA_UNSYNC'),
    ('''    struct timex nano={0};
    nano.modes=ADJ_NANO;
    check_cancel(timer);
    boundary();
    int status=adjtimex(&nano);
    boundary();
    REQ(status==TIME_ERROR);''',
     '''    /* The post-reboot baseline already uses microseconds. No preparation write. */
    check_cancel(timer);
    boundary();
    REQ(strict_base(virgin));'''),
])
edit('supervisor.c', [('base_writes==1', 'base_writes==0')])
edit('trace.inc', [
    ('''        if(!tx.modes||tx.modes==ADJ_OFFSET_SS_READ)continue;
        if(!strcmp(action,"baseline")){
            expected.modes=ADJ_NANO;
            CHECK(!base_writes&&!writes&&!memcmp(&tx,&expected,sizeof tx));
            base_writes++;continue;
        }''',
     '''        if(!tx.modes||tx.modes==ADJ_OFFSET_SS_READ){
            if(bounded){
                CHECK(w.n<15);
                CHECK(tx.modes==((w.n%3)==1 ? ADJ_OFFSET_SS_READ : 0));
                w.stamps[w.n++]=ns(CLOCK_BOOTTIME);
            }
            continue;
        }
        CHECK(strcmp(action,"baseline"));'''),
    ('CHECK(base_writes==1 && !writes);','CHECK(!base_writes && !writes && w.n==9);'),
    ('expected.modes=0x6016;', 'expected.modes=0x5016;'),
])
edit('watch.inc', [
    ('    int accepted;', '    int accepted, n;\n    long long stamps[15];'),
    ('valid=valid&&consumed;', 'valid=valid&&consumed&&w.n==15;'),
    ('           w.decision,w.decision-w.first,w.deadline-w.decision,w.accepted,!!w.effect);',
     '''           w.decision,w.decision-w.first,w.deadline-w.decision,w.accepted,!!w.effect);
    printf("READS n=%d stamps=",w.n);
    for(int i=0;i<w.n;i++)printf("%s%lld",i?",":"",w.stamps[i]);
    puts("");'''),
])
