"""One-sided synthetic slew in [1999, 2000] ppm. Never accept a faster clock."""
from hashlib import sha256
from pathlib import Path

updates = {}
for name, digest, old, new in (
    ("writer.c", "7641a7934d1216ec282ea44d853d2fc35a4a65d978a2f400bcf9513c23745e67",
     "x.rate.tick==10020 && x.rate.freq==0",
     "x.rate.tick==10020 && x.rate.freq>=-SCALE && x.rate.freq<=0"),
    ("supervisor.c", "b1479bebfaa9d6189ea6295c0aaa3b1505d0ccd23d1085748bc994dabe7d1368",
     "tx.tick==10020 && !tx.freq", "tx.tick==10020 && tx.freq>=-65536 && tx.freq<=0"),
):
    path = Path("boundlab") / name
    if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit("unexpected base")
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit("unexpected template")
    updates[path] = source.replace(old, new)
for path, source in updates.items():
    path.write_text(source)
