"""Build the LOCAL13 archive check for GATEWAY3 in memory. No site I/O.

Use before sealing a fresh guest. This transformation neither binds the live
generation nor authorizes a run. The separate outer identity check stays intact.
"""
import ast
import hashlib

EVIDENCE_SOURCE = "65b0c1035730e705aa58ae19f8e3aa76811ade7a118456043e8c42d0d121017b"
IDENTITY_SOURCE = "062c3d6dc0f96988513d002a2c9129986e1e9702b2554c028c9cc8138570ba9f"
ARCHIVE = "0d7bf92e3db2487d7f3ad735f22495f64992c25028255288d862d608baee2727"
LEGACY = "4e06f2be10ae38f13ce773135064bc65ea1bf4df59925c4ccecc063167eb8f2d"
INSTALLED = "c58c23eaabbc5fa9a39141c091478c94f9890e6c573578bcdb108c7c437c16eb"


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _literal(tree, key):
    node, = [n for n in tree.body if isinstance(n, ast.Assign)
             and len(n.targets) == 1 and getattr(n.targets[0], "id", None) == key]
    return ast.literal_eval(node.value)


def prepare(guest):
    """Return source text. Refuse other generations of the embedded verifier."""
    tree = ast.parse(guest)
    evidence = _literal(tree, "EVIDENCE")
    identity, = [n for n in tree.body if getattr(n, "name", None) == "identity9"]
    if (_digest(evidence) != EVIDENCE_SOURCE or _literal(tree, "APPHASH") != INSTALLED
            or _digest(ast.get_source_segment(guest, identity)) != IDENTITY_SOURCE):
        raise ValueError("unrecognized archive verifier or gateway")
    # Use the exact absolute path already pinned by the outer check. An
    # identical basename or digest at a different path cannot select a row.
    path, = [n.value for n in ast.walk(identity) if isinstance(n, ast.Constant)
             and isinstance(n.value, str) and n.value.startswith("/")]
    # The embedded verifier runs in its own namespace. Bind both versions
    # there. Keep its file count, all 52 on-disk hashes and profile checks.
    old = " saved=read(w/'files.json')"
    new = f""" raw=ac.verify(w/'files.json')
 assert sha(raw)=={ARCHIVE!r}
 def unique(pairs):
  obj=dict(pairs)
  assert len(obj)==len(pairs)
  return obj
 archive=json.loads(raw,object_pairs_hook=unique)
 gateway={path!r}
 assert archive[gateway]['sha']=={LEGACY!r}
 saved=archive.copy()
 saved[gateway]=dict(archive[gateway],sha={INSTALLED!r})"""
    line = "EVIDENCE=" + repr(evidence)
    if evidence.count(old) != 1 or guest.splitlines().count(line) != 1:
        raise ValueError("unexpected verifier layout")
    updated = evidence.replace(old, new)
    compile(updated, "<embedded checks>", "exec")
    result = guest.replace(line, "EVIDENCE=" + repr(updated), 1)
    compile(result, "<new guest>", "exec")
    return result
