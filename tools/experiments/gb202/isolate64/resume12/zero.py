"""Restrict a temporary lab profile to exact zero drift and baseline."""
from hashlib import sha256
from pathlib import Path

updates = {}
for name, digest, pairs in (
    ("src/config", "02f31dc426987b591606f24ce8b8f016e5be0bfa3a93151bcf39b04cf12313c7", [
        ("maxslewrate 19790", "maxslewrate 19970"),
        ("maxdrift 100", "maxdrift 0"),
        ("/var/lib/chrony/chrony.drift", "/run/chrony/temporary.drift"),
    ]),
    ("boundlab/writer.c", "51189cd31661fc64932f8c27d40adb1f77290971ea5b74c13a55c6f85633c94f", [
        ("x.rate.tick==10198 && x.rate.freq>=-12*SCALE && x.rate.freq<=-8*SCALE",
         "x.rate.tick==10200 && x.rate.freq==-30*SCALE"),
    ]),
    ("boundlab/supervisor.c", "741ddb8b1af3563ac8dce5aa7446407ddeb1e7bd81f462ffdd708d1baa67bff0", [
        ("tx.tick==10198 && tx.freq>=-12*65536 && tx.freq<=-8*65536",
         "tx.tick==10200 && tx.freq==-30*65536"),
        ("tx.tick==10198&&tx.freq>=-12*65536&&tx.freq<=-8*65536",
         "tx.tick==10200&&tx.freq==-30*65536"),
        ("1019788", "1019969"), ("1019792", "1019971"),
        ('    if(clean){\n        CHECK(!writer("observe",0)&&!writes);',
         '''    if(clean){
        struct timex before={0},after={0};
        CHECK(adjtimex(&before)==TIME_ERROR&&before.tick==10000&&!before.freq);
        CHECK(!writer("observe",0)&&!writes);'''),
        ('        step("verify");sync_is("later",0);continuous();',
         '''        CHECK(adjtimex(&after)==TIME_ERROR&&after.tick==10000&&!after.freq);
        CHECK(before.status==STA_UNSYNC&&after.status==STA_UNSYNC);
        CHECK(before.maxerror==16000000&&after.maxerror==16000000);
        step("verify");sync_is("later",0);continuous();'''),
    ]),
):
    path = Path(name)
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base")
    source = path.read_text()
    for old, new in pairs:
        if source.count(old) != (2 if old in ("1019788", "1019792") else 1):
            raise SystemExit("unexpected template " + old)
        source = source.replace(old, new)
    updates[path] = source
for path, source in updates.items():
    path.write_text(source)
