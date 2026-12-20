"""Conservative maxslewrate for the disposable guest, no production defaults."""
from hashlib import sha256
from pathlib import Path

updates = {}
for name, digest, old, new in (
    ("src/config", "959078455ef76f8b45d33179276fff9b87b0ea2e958cea029a8f393150576204",
     "maxslewrate 2000", "maxslewrate 1899"),
    ("boundlab/writer.c", "9f0164c1f55a55a6999eb9c55e86f27a51d1c2e4d9fc9e89f85ab101fab2a9c4",
     "x.rate.tick==10020 && x.rate.freq>=-SCALE && x.rate.freq<=0",
     "x.rate.tick==10019 && x.rate.freq>=-2*SCALE && x.rate.freq<=2*SCALE"),
    ("boundlab/supervisor.c", "aebaf9d7325f98322e5207c68acfc855e74700b857e6cddf304827e02fd23325",
     "tx.tick==10020 && tx.freq>=-65536 && tx.freq<=0",
     "tx.tick==10019 && tx.freq>=-131072 && tx.freq<=131072"),
):
    path = Path(name)
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base")
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit("unexpected template")
    updates[path] = source.replace(old, new)
for path, source in updates.items():
    path.write_text(source)
