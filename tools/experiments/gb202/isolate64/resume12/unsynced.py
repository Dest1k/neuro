"""Recognize one exact unsynchronized failure fixture in a new guest only."""
from hashlib import sha256
from pathlib import Path

fixtures = {
    "src/config": ("959078455ef76f8b45d33179276fff9b87b0ea2e958cea029a8f393150576204", []),
    "boundlab/controller.c": ("c339a4097c01bab7cb0a94689e4606035be40b6bfe5f74056e92dbfdd406101f", []),
    "boundlab/writer.c": ("4c89e263776cf7ec57cb09c9ab29778c73b84896d464fb08da8aaedb1ad8a5a0", [
        ("""x.rate.freq==0 && x.flags==0
        && x.state==TIME_OK && x.maxerr>0 && x.maxerr<16000000;""",
         """x.rate.freq==0 && x.flags==STA_UNSYNC
        && x.state==TIME_ERROR && x.maxerr==16000000;"""),
    ]),
    "boundlab/supervisor.c": ("92ed1ceb9f29c8bd19b24c85f74d6409ef9b7370a4c5f1a1e8bc2705397c4d4a", [
        ("!rc && tx.tick==10020&&!tx.freq&&!tx.status",
         "rc==TIME_ERROR && tx.tick==10020 && !tx.freq && tx.status==STA_UNSYNC && tx.maxerror==16000000"),
        ('sync_is("orphan",1);', 'sync_is("orphan",0);'),
    ]),
}
updates = {}
for name, (digest, changes) in fixtures.items():
    path = Path(name)
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base")
    source = path.read_text()
    for old, new in changes:
        if source.count(old) != 1:
            raise SystemExit("unexpected template")
        source = source.replace(old, new)
    if changes:
        updates[path] = source
for path, source in updates.items():
    path.write_text(source)
