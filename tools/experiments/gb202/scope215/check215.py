# SPDX-License-Identifier: MIT
"""Offline check of the lexical decision only. No session entry point is called."""
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compose215 import NOTE, NOTE_REF, LIMIT, ANCHOR, BASE, CHECK, MESSAGE, PHRASE, REFERENCE, digest, read_kit


def check(base, out, seal, message, ref, note, note_ref):
    old, new = read_kit(base, BASE), read_kit(out, seal)
    name = "./session81.py"
    assert old.keys() == new.keys() and [f for f in new if old[f] != new[f]] == [name]
    assert digest(message.read_bytes()) == MESSAGE and digest(ref.read_bytes()) == REFERENCE
    data = new[name].decode()
    assert data.count(CHECK) == 1
    assert data.replace(CHECK, "").replace(str(out), str(base)) == old[name].decode()
    rule = data[data.index(ANCHOR):data.index("def known(")]
    tail = compile(textwrap.dedent(rule), "lexical-check", "exec")
    amended = compile(textwrap.dedent(CHECK + rule), "lexical-check", "exec")
    body = ref.read_text()
    event = message.stem.removesuffix("-TRACE210")

    def blocks(code, info, u=message, msg=MESSAGE, sha=REFERENCE, kind="CONTROL"):
        q = {"message": {"sha256": msg}}
        m = {"kind": kind, "ref": {"sha256": sha}}
        try:
            exec(code, {"m": m, "q": q, "event": event, "u": u, "info": info, "re": re})
        except RuntimeError as err:
            assert str(err) == "check " + u.stem
            return True
        return False

    assert blocks(tail, body) and not blocks(amended, body)
    assert blocks(amended, body, Path(event + "-OTHER.json"))
    assert blocks(amended, body, sha="") and blocks(amended, body, msg="")
    assert blocks(amended, body, kind="RESULT")
    assert blocks(amended, body.replace(PHRASE, ""))
    for directive in ("СТОП", "не запускай", "отменить", "pause", "отозвать"):
        assert blocks(amended, body + " " + directive)
        assert blocks(amended, directive, Path(event + "-OTHER.json"))
    assert digest(note.read_bytes()) == NOTE and digest(note_ref.read_bytes()) == NOTE_REF
    other = note_ref.read_text()
    assert blocks(tail, other, note, NOTE, NOTE_REF)
    assert not blocks(amended, other, note, NOTE, NOTE_REF)
    assert blocks(amended, other, note, NOTE, "")
    assert blocks(amended, other.replace(LIMIT, ""), note, NOTE, NOTE_REF)
    assert blocks(amended, other + " СТОП", note, NOTE, NOTE_REF)
    for f in sys.argv[8:]:
        assert not blocks(amended, Path(f).read_text(), Path(f))
    print("Only the reviewed phrases changed. Other controls and worker bytes match.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run with assertions")
    check(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5]),
          Path(sys.argv[6]), Path(sys.argv[7]))
