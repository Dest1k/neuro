# SPDX-License-Identifier: MIT
"""Offline source adapters for the three-file BURST137 and CUT138 kits.

The manifest lives one level above the kit. Only the three checked members
travel. A successful worker leaves one nested pair of journals and its
template, each with a separate empty lock. A verified race exit in the
first arm leaves the untouched second copy without a lock. Unknown
outcomes stay in place.
"""
import hashlib
from inspect import getsource
from pathlib import Path
import re
import stat


_MANIFEST = "e540800c82f67f871040bd6e2d856293d287aa245977419ad2e8381877b42b54"
_CUT_MANIFEST = "6eabfba1a5b35d2c05f1fd442ceafe092e21d96db15449eb769e1c616ec30897"


def _identity(st):
    # Match the existing host helper. atime may advance during a read.
    return (st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid, st.st_nlink,
            st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _kit(package):
    root = Path(package).absolute()
    names = ("burst137", "parent.py", "verify.py")
    if (root.name != "kit" or root.resolve(strict=True) != root
            or sorted(x.name for x in root.iterdir()) != list(names)):
        raise ValueError("unexpected kit")

    def read(path, limit):
        st = path.lstat()
        if not (stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= limit):
            raise ValueError("unsafe member")
        raw = path.read_bytes()
        if _identity(path.lstat()) != _identity(st) or len(raw) != st.st_size:
            raise ValueError("member changed")
        return raw

    manifest = read(root.parent / "SHA256SUMS", 4096)
    if hashlib.sha256(manifest).hexdigest() != _MANIFEST:
        raise ValueError("wrong manifest")
    data = {n: read(root / n, (16 if n == "burst137" else 1) << 20) for n in names}
    expected = "".join(f"{hashlib.sha256(v).hexdigest()}  kit/{k}\n" for k, v in data.items())
    if manifest != expected.encode("ascii") or sorted(x.name for x in root.iterdir()) != list(names):
        raise ValueError("kit changed")
    return data


def _proof(proof):
    fields = ("restored", "clear", "gone", "group_empty", "slot_released")
    if not all(proof.get(k) is True for k in fields):
        raise ValueError("unverified restoration")
    frames = proof.get("frames")
    if type(frames) is not dict or set(frames) != {"template", "first", "second"}:
        raise ValueError("expected three verified journals")
    for h in (proof.get("binding"), proof.get("evidence"), *frames.values()):
        if type(h) is not str or not re.fullmatch("[0-9a-f]{64}", h):
            raise ValueError("missing evidence")
    rc = proof.get("rc")
    if type(rc) is not int or rc not in (0, 3):
        raise ValueError("unresolved worker exit")
    if frames["first"] == frames["template"] or (frames["first"] == frames["second"]) != (rc == 0):
        raise ValueError("journal state contradicts exit")
    return {k: proof[k] for k in ("operation", "generation", "binding", "evidence", "frames", "rc", *fields)}


def _owned(name, spec):
    if name.startswith("worker25/"):
        return name[9:] in spec
    return any(name == "w25data/pair/" + frame + ext
               for frame in ("template", "first", "second") for ext in ("", ".lock"))


def _validate(items, seal):
    spec, sent, frames = seal["spec"], seal["sent"], seal["proof"]["frames"]
    dirs = {".": (0o40710, 0, 58421, 4), "worker25": (0o40550, 0, 58421, 2),
            "w25data": (0o40700, 58421, 58421, 3), "w25data/pair": (0o40700, 58421, 58421, 2)}
    journals = {"w25data/pair/" + frame: digest for frame, digest in frames.items()}
    files = {"worker25/" + k for k in spec} | set(journals) | {k + ".lock" for k in journals}
    race = seal["proof"]["rc"] == 3
    first_race = race and frames["second"] == frames["template"]
    if first_race:
        files.remove("w25data/pair/second.lock")
    sizes = {"template": 1413, "first": 1413 if first_race else 221, "second": 1413 if race else 221}
    if type(items) is not dict or set(items) != set(dirs) | files:
        raise ValueError("unexpected artifacts or incomplete run")
    ids = {sent["parent"][1]}
    for name, row in items.items():
        if type(row) is not list or len(row) != 10:
            raise ValueError("invalid inventory")
        meta, h = row[:9], row[9]
        if (not all(type(n) is int and 0 <= n < 2**64 for n in meta)
                or meta[0] != sent["parent"][0] or not meta[1] or meta[1] in ids):
            raise ValueError("aliased artifact")
        ids.add(meta[1])
        if name in dirs:
            if tuple(meta[2:6]) != dirs[name] or h is not None:
                raise ValueError("directory ownership")
            if name in (".", "worker25") and meta != sent["root" if name == "." else "kit"]:
                raise ValueError("changed directory")
            if name == "w25data" and meta[:5] != sent["data"][:5]:
                raise ValueError("changed scratch")
        elif name.startswith("worker25/"):
            leaf = name[9:]
            mode = 0o100550 if leaf == "burst137" else 0o100440
            if (meta != sent["inventory"][leaf] or meta[2:6] != [mode, 0, 58421, 1]
                    or [meta[6], h] != spec[leaf]):
                raise ValueError("changed kit member")
        else:
            if meta[2:6] != [0o100600, 58421, 58421, 1]:
                raise ValueError("journal ownership")
            if name.endswith(".lock"):
                if meta[6] or h != hashlib.sha256(b"").hexdigest():
                    raise ValueError("unexpected lock contents")
            elif meta[6] != sizes[name.rsplit("/", 1)[-1]] or h != journals[name]:
                raise ValueError("journal disagrees with observation")
    return sum(items[n][6] for n in journals)


def _content(name, raw, seal):
    if name.startswith("worker25/"):
        return
    if name.endswith(".lock"):
        if raw:
            raise ValueError("nonempty lock")
        return
    h = seal["proof"]["frames"][name.rsplit("/", 1)[-1]]
    if len(raw) not in (221, 1413) or hashlib.sha256(raw).hexdigest() != h:
        raise ValueError("unexpected journal")


def _block(src, begin, end, replacement):
    i = src.index(begin)
    return src[:i] + replacement + src[src.index(end, i + len(begin)):]


def _base(src, digest):
    if hashlib.sha256(src.encode()).hexdigest() != digest:
        raise ValueError("unrecognized package template")
    old = src.split('ROOT = "', 1)[1].split('"', 1)[0]
    src = src.replace(old, str(Path(old).with_name("sol-burst137-20261223")))
    return src.replace("four-rank", "BURST137").replace(
        "def _identity(st):", "_MANIFEST = " + repr(_MANIFEST) + "\n\n\n" +
        getsource(_kit) + "\n\ndef _identity(st):")


def adapt_delivery(src: str) -> str:
    src = _base(src, "e1f1dd06454d862e982c7461c000a7cf4b1067553d0444ff62a62bbfc2519ca4")
    src = _block(src, "DATA_KEYS = ", "def _need(", 'DATA_KEYS = ("data",)\nELF = "burst137"\n\n\n')
    src = _block(src, "def _spec(package):", "    return {k: [len(v)",
                 "def _spec(package):\n    data = _kit(package)\n")
    src = src.replace('self.spec["SHA256SUMS"][1]', '_MANIFEST').replace('live19_miner', 'burst137')
    for old, new in (("0o100750", "0o100550"), ("0o100640", "0o100440"),
                     ("0o40750", "0o40550"), ("0o750", "0o550"), ("0o640", "0o440")):
        src = src.replace(old, new)
    compile(src, "burst-delivery", "exec")
    return src


def adapt_retire(src: str) -> str:
    src = _base(src, "92e299528b1f6810bcc9f6001539b1985c711e5733b264822be6659dacf294c9")
    src = _block(src, "WORKDIRS = ", "def _sha(", 'WORKDIRS = {"0": ("w25data", "data")}\n\n\n')
    src = _block(src, "def _owned(", "def _logs(", getsource(_owned) + "\n\n" + getsource(_validate) + "\n\n")
    src = _block(src, "def _content(", "def _guest25(", getsource(_content) + "\n\n")
    src = src.replace('"sol-pair25*"', '"sol-pair25*", "sol-burst137*"')
    src = src.replace('b"sol-pair25" not in raw', 'b"sol-pair25" not in raw and b"sol-burst137" not in raw')
    src = _block(src, "            owner = 58421", "        if expected is not None:", '''            assert st[2:6] == [0o100600, 58421, 58421, 1]
            assert (st[6] == 0 if leaf.endswith(".lock") else st[6] in (221, 1413))
''')
    src = _block(src, '                if key == "." and leaf', '                items[name] = capture', '''                name = leaf if key == "." else key + "/" + leaf
                if name in dirs:
                    continue
''')
    src = _block(src, '        for key in (*WORKDIRS,', '            assert not os.listdir(fd)', '''        for key in ("w25data/pair", "w25data", "worker25", "."):
            fd = dirs[key]
            parent, leaf = (tmp, root.name) if key == "." else subkey(key)
''')
    src = _block(src, '            assert meta(os.fstat(dirs[name]))', '        items = snapshot()', '''            assert meta(os.fstat(dirs[name]))[:5] == sent[key][:5]
        dirs["w25data/pair"] = directory("pair", dirs["w25data"])
''')
    src = _block(src, 'def _package(package, delivery):', '    spec = {n: [len(raw)', '''def _package(package, delivery):
    result = _kit(package)
    _need(set(result) == set(delivery["inventory"]) and delivery["pin"] == _MANIFEST, "wrong kit")
''')
    src = src.replace("class Plan:", getsource(_proof) + "\n\nclass Plan:")
    src = _block(src, '        _need(all(proof[k]', '        _need(re.fullmatch("[a-f0-9]{32}"',
                 '        proof = _proof(proof)\n')
    src = src.replace('for name, row in rows[0]["items"].items():',
                      'for name, row in sorted(rows[0]["items"].items()):')
    src = src.replace('        for folder in root.iterdir():',
                      '        _sync(root / "w25data/pair")\n        for folder in root.iterdir():')
    compile(src, "burst-retire", "exec")
    return src


def _cut_source(src):
    # Specialize the pinned adapters, including their embedded guest sources.
    return (src.replace(_MANIFEST, _CUT_MANIFEST)
            .replace("burst137", "cut138").replace("BURST137", "CUT138"))


def adapt_cut_delivery(src: str) -> str:
    src = _cut_source(adapt_delivery(src))
    compile(src, "cut-delivery", "exec")
    return src


def _cut_journals(src):
    # The shorter scope occurs twice in the open frame and once after folding.
    src = re.sub(r"\b1413\b", "1409", src)
    src = re.sub(r"\b221\b", "219", src)
    return _block(src, '    if frames["first"] == frames["template"]', '    return {k: proof[k]', '''    prefix = proof.get("prefix")
    if type(prefix) is not int or prefix not in (1, 15):
        raise ValueError("unverified cut prefix")
    fields += ("prefix",)
    # Width 2 cancels one operation. Width 16 cancels one only at prefix 15.
    if (frames["first"] == frames["template"]
            or (rc == 0 and frames["second"] == frames["template"])
            or (frames["first"] == frames["second"]) != (rc == 0 and prefix == 15)):
        raise ValueError("journal state contradicts cut or exit")
''')


def adapt_cut_retire(src: str) -> str:
    src = _cut_journals(_cut_source(adapt_retire(src)))
    compile(src, "cut-retire", "exec")
    return src
