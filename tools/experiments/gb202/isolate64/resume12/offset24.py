"""New disposable guest only, keep the same slew and rollback checks."""
import hashlib
from pathlib import Path

for name, sha, old, new in (
    ("src/config", "71646e021ddbe833666eead2c0824e48a84cbe5ef2af8400ad74df4c8ac3198a",
     "maxchange 1 0 0", "maxchange 30 0 0"),
    ("boundlab/controller.c", "9f11de92b9ab0014f84438d9e6a332e0efcbc069643f7e75c9c6315d0bc75a5f",
     "x.offset=0.837+", "x.offset=24.0+"),
):
    path = Path(name)
    if path.resolve() != Path.cwd() / path or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise SystemExit("unexpected base")
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit("unexpected template")
    path.write_text(source.replace(old, new))
