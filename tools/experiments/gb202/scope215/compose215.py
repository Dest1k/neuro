# SPDX-License-Identifier: MIT
"""Reproduce the reviewed TRACE210 and SCOPE215 checklist correction in a sibling kit."""
import ast
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dual176"))
from assemble import digest, read_kit

BASE = "365ff907b5f4dc256368c77ae135331896d7a651128563f2ccad8c68a1c49f49"
MESSAGE = "2b73980b9ecef6a9837276127af9c03707ae1692e9015118f5e84192edb81a12"
REFERENCE = "2f690d61bc8f216971909d3d5da32a41bd1d0f6ffb51255e119efccea13b00ea"
PHRASE = "AGENTS.md, решение, стоп, состояние и эффекты."
REVIEWED = "AGENTS.md, решение, наличие запроса на прекращение, состояние и эффекты."
NOTE = "b8122706584ab0ecb546674a53771f8e55830ba4eb2cc072b02c7446b55251b5"
NOTE_REF = "4fd8636b866bbfb7df858b8ada0a07bdc4ac12f827e154f8b40609d62db33571"
LIMIT = "продолжения при прямом запрете или действий при неясном результате"
CLEAR = "продолжения без действующего разрешения или действий при неясном результате"
ANCHOR = "   if m['kind'] not in ('CONTROL','RESULT') or re.search("
CHECK = f"""   if u.stem==event+'-TRACE210':
    if (m['kind']!='CONTROL' or q['message']['sha256']!='{MESSAGE}'
        or m['ref']['sha256']!='{REFERENCE}' or info.count({PHRASE!r})!=1):
     raise RuntimeError('check '+u.stem)
    info=info.replace({PHRASE!r},{REVIEWED!r},1)
   if u.stem==event+'-SCOPE215':
    if (m['kind']!='CONTROL' or q['message']['sha256']!='{NOTE}'
        or m['ref']['sha256']!='{NOTE_REF}' or info.count({LIMIT!r})!=1):
     raise RuntimeError('check '+u.stem)
    info=info.replace({LIMIT!r},{CLEAR!r},1)
"""


def compose(base, output):
    if base.parent != output.parent or output.exists() or output.is_symlink():
        raise ValueError("use an unused sibling directory")
    files = read_kit(base, BASE)
    name = "./session81.py"
    source = files[name].decode()
    before = f"v81=P({str(base)!r})"
    if source.count(before) != 1 or source.count(ANCHOR) != 1:
        raise ValueError("unexpected session source")
    after = source.replace(before, f"v81=P({str(output)!r})").replace(ANCHOR, CHECK + ANCHOR)
    ast.parse(after)
    files[name] = after.encode()
    output.mkdir(mode=0o700)
    (output / "package").mkdir(mode=0o700)
    for rel, data in files.items():
        dest = output / rel
        dest.write_bytes(data)
        dest.chmod(0o500 if rel == "./package/live19_miner" else 0o400)
    manifest = "".join(f"{digest(files[k])}  {k}\n" for k in sorted(files)).encode()
    (output / "SHA256SUMS").write_bytes(manifest)
    return digest(manifest)


if __name__ == "__main__":
    print(compose(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).absolute()))
