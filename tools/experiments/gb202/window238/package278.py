# SPDX-License-Identifier: MIT
"""Bind one build-qualified check278 image to the existing B placement path.

The caller supplies the independently verified build. No path, transport,
external process, worker execution or change to the A release is needed here.
"""
from hashlib import sha256

from tools.experiments.gb202.window238.session import _once


_MANIFEST = "package/SHA256SUMS"
_READER = "package/check278"
_W32 = {
    _MANIFEST: "4ba8f40afe2c96455cc63f6241f907d9e46d80b51c419a5c7eca2522ff6f7164",
    "delivery83.py": "08127ac4ea33b12b87d8cf28dc01475763c41138e11edd0999f1472d33443a17",
    "retire83.py": "92e299528b1f6810bcc9f6001539b1985c711e5733b264822be6659dacf294c9",
    "replay26.py": "9060a5c9c6eb4e8d65132b23594f7cef6fa3d244ba4be0cb8231219b9b88bf58",
}
_RESUME265 = "138fed17c0091cc165cfb762da84a675011826769bd013dd351c9c69c8000edd"


def _sha(data):
    return sha256(data).hexdigest()


def _manifest(files, reader, *, built):
    # ELF64, little-endian, ET_DYN, x86-64. The header alone cannot establish
    # provenance. Pin this exact image and length in the independent consumers.
    if (type(reader) is not bytes or not 64 <= len(reader) <= 16 << 20
            or reader[:7] != b"\x7fELF\x02\x01\x01"
            or reader[16:24] != b"\x03\x00\x3e\x00\x01\x00\x00\x00"
            or reader[52:54] != b"\x40\x00"):
        raise ValueError("unexpected reader image")
    if (type(files) is not dict or not files.keys() >= _W32.keys()
            or (_READER in files) != built
            or any(type(k) is not str or type(v) is not bytes for k, v in files.items())):
        raise ValueError("invalid W32 inventory")
    # W32 lists Python files in lexical order followed by the miner. Rebuild
    # this prefix from bytes so an extra, omitted or replaced member fails.
    names = files.keys() - _W32.keys() - {_READER}
    if any(not k.startswith("package/") or not k[8:].isascii()
           or "/" in k[8:] or not k[8:].isprintable() for k in names):
        raise ValueError("invalid package name")
    order = sorted(names, key=lambda k: (k == "package/live19_miner", k))
    prefix = b"".join(f"{_sha(files[k])}  {k[8:]}\n".encode() for k in order)
    result = prefix + f"{_sha(reader)}  check278\n".encode()
    if _sha(prefix) != _W32[_MANIFEST] or files[_MANIFEST] != (result if built else prefix):
        raise ValueError("changed package or manifest")
    return result


def _edits(reader, pin):
    size, digest = len(reader), _sha(reader)
    spec = repr([size, digest])
    package = (f"PACKAGE = {_W32[_MANIFEST]!r}", f"PACKAGE = {pin!r}")
    return {
        "delivery83.py": (
            ('"SHA256SUMS", ELF, *(', '"SHA256SUMS", ELF, "check278", *('),
            ('(16 << 20 if name == ELF else 1 << 20)',
             f'({size} if name == "check278" else 16 << 20 if name == ELF else 1 << 20)'),
            ('    lines = data["SHA256SUMS"]',
             f'    _need(len(data["check278"]) == {size} and _sha(data["check278"]) == {digest!r},'
             ' "unqualified reader")\n    lines = data["SHA256SUMS"]'),
            ('    piece = base64.b64decode(',
             f'    assert spec.get("check278") == {spec}\n    piece = base64.b64decode('),
            ('0o100750 if name == "live19_miner"',
             '0o100700 if name == "check278" else 0o100750 if name == "live19_miner"'),
            ('0o750 if name == "live19_miner"',
             '0o700 if name == "check278" else 0o750 if name == "live19_miner"'),
            ('0o100750 if name == ELF',
             '0o100700 if name == "check278" else 0o100750 if name == ELF'),
        ),
        "retire83.py": (
            ('    workdirs = dict(WORKDIRS.values())',
             f'    _need(spec.get("check278") == {spec}, "changed reader")\n'
             '    workdirs = dict(WORKDIRS.values())'),
            ('0o100750 if leaf == "live19_miner"',
             '0o100700 if leaf == "check278" else 0o100750 if leaf == "live19_miner"'),
            ('[.]py|live19_miner|SHA256SUMS', '[.]py|live19_miner|check278|SHA256SUMS'),
        ),
        "replay26.py": (package,),
    }


def _scripts(files, reader, pin, *, built):
    # On a second binding step recover the pinned input by undoing only our
    # exact edits. Never bless unrelated mutations by hashing an edited script.
    output = {}
    for name, edits in _edits(reader, pin).items():
        src = files[name].decode()
        if built:
            for old, new in reversed(edits):
                src = _once(src, new, old)
        if _sha(src.encode()) != _W32[name]:
            raise ValueError("unexpected W32 helper")
        if not built:
            for old, new in edits:
                src = _once(src, old, new)
            compile(src, name, "exec", dont_inherit=True)
            output[name] = src.encode()
    return output


def build(w32: dict[str, bytes], reader: bytes) -> dict[str, bytes]:
    """Return a fresh B kit with the original worker dependencies unchanged."""
    manifest = _manifest(w32, reader, built=False)
    scripts = _scripts(w32, reader, _sha(manifest), built=False)
    return {**w32, **scripts, _MANIFEST: manifest, _READER: reader}


def _verify(built):
    reader = built.get(_READER) if type(built) is dict else None
    pin = _sha(_manifest(built, reader, built=True))
    _scripts(built, reader, pin, built=True)
    return reader, pin


def worker(source: str, built: dict) -> str:
    """Bind the resume265 worker before resume265.with_worker_pin."""
    if type(source) is not str or _sha(source.encode()) != _RESUME265:
        raise ValueError("expected the resume265 worker")
    reader, pin = _verify(built)
    source = _once(source, f"PACKAGE = {_W32[_MANIFEST]!r}", f"PACKAGE = {pin!r}")
    source = _once(source, "[.]py|live19_miner)", "[.]py|live19_miner|check278)")
    source = _once(source, "        regular(kit / f)", f"""        member = regular(kit / f)
        if f == 'check278':
            need(stat.S_IMODE(member.st_mode) == 0o700 and member.st_size == {len(reader)},
                 'reader metadata')""")
    source = _once(source, "need(entries.get('live19_miner') == ELF and",
                   f"need(entries.get('check278') == {_sha(reader)!r} and\n"
                   "         entries.get('live19_miner') == ELF and")
    compile(source, "<worker278>", "exec", dont_inherit=True)
    return source


def session(source: str, built: dict) -> str:
    """Refresh only the four delivery, retirement, replay and package links."""
    _verify(built)
    anchors = {
        "delivery83.py": "mod=v81/'delivery83.py';assert sha(mod)==",
        "retire83.py": "mod=v81/'retire83.py';assert sha(mod)==",
        "replay26.py": "script=v81/'replay26.py';assert sha(script)==",
        _MANIFEST: "assert sha(package/'SHA256SUMS')==",
    }
    for name, prefix in anchors.items():
        source = _once(source, prefix + repr(_W32[name]), prefix + repr(_sha(built[name])))
    compile(source, "<session278>", "exec", dont_inherit=True)
    return source
