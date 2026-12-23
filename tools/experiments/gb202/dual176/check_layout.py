"""Exercise an assembled local kit without starting a worker or dispatching a window."""
import ast
import re
import runpy
import sys
from pathlib import Path


def literal(root, source, name):
    node, = [v for v in ast.parse((root / source).read_bytes()).body
             if isinstance(v, ast.Assign) and getattr(v.targets[0], "id", None) == name]
    return ast.literal_eval(node.value)


def main(root, count):
    if count not in (2, 4) or not __debug__:
        raise ValueError("use python3 -IBS check_layout.py KIT 2|4")
    build = runpy.run_path(str(root / "test_bundle.py"))["build"]
    a, b = map(build, "AB")
    assert a["release/client.py"] == b["release/client.py"]
    sig = re.compile(rb"^CHECKS26='([a-f0-9]{64})'", re.M)
    assert sig.search(a["release/job.py"])[1] == sig.search(b["release/job.py"])[1]
    selected = "expected['physical_uuids']" + ("[:2]" if count == 2 else "")
    assert ("gpu_uuid=tuple(" + selected + ")").encode() in b["release/job.py"]
    ranks = tuple(map(str, range(count)))
    assert literal(root, "worker25.py", "RANKS") == ranks
    replay = runpy.run_path(str(root / "replay26.py"))
    assert replay["RANKS"] == ranks
    delivery = runpy.run_path(str(root / "delivery83.py"))
    keys = tuple("data" + (r if r != "0" else "") for r in ranks)
    if count == 4:
        assert delivery["DATA_KEYS"] == keys
        assert 'workdirs = {key: root / ("w25" + key) for key in DATA_KEYS}' in delivery["_BODY"]
    else:
        # SETTLE117 puts the literal two-directory mapping into its placement code.
        assert 'workdirs = {"data": root / "w25data", "data1": root / "w25data1"}' in delivery["_BODY"]
    work = {r: ("w25" + key, key) for r, key in zip(ranks, keys)}
    assert literal(root, "retire83.py", "WORKDIRS") == work
    assert replay["WORK"] == {r: v[0] for r, v in work.items()}
    session = (root / "session81.py").read_text()
    for r, (folder, _) in work.items():
        assert f"'{r}':sha(src/'{folder}/test.ledger')" in session
    cfg = dict(PROXY=1, APPGEN="d"*32, boot="b"*64, instance="a"*64,
               miner=1, runtime=1, floor=dict(revision=1))
    transfer = delivery["Plan"](root / "package", cfg, "c"*32, "offline", "d"*64, "pass")
    assert transfer.pin == replay["PACKAGE"]
    print(f"{count} ranks, {len(work)} ledgers, {transfer.count} parts, worker {delivery['ELF_PIN']}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), int(sys.argv[2]))
