# SPDX-License-Identifier: MIT
"""Compile a private, single-use, gateway-only candidate. No I/O to an operator."""

import hashlib
import importlib.util
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
TEMPLATE = "d161c46739ae2826127ef65758f000aa51b84684c596b427b7a213965d54dd9d"
EVIDENCE = "639602c15db9b03361b8830417e0df68ad4acfaae6b5c6bad747c7a52efc36d6"
# Open preparation, launch margin, guest observation and final evidence.
PREPARE = 20 + 22 + 32 + 25 + 16 + 20



def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, pin):
    if not path.is_file() or path.resolve(strict=True) != path:
        raise ValueError("unverified path")
    data = path.read_bytes()
    if digest(data) != pin:
        raise ValueError("source changed")
    return data


def inputs(root, manifest, pin):
    return {key: read(root / key, check).decode()
            for check, key in (line.split("  ", 1) for line in
                               read(root / manifest, pin).decode().splitlines())}


def part(name):
    spec = importlib.util.spec_from_file_location(Path(name).stem, HERE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FINISH = part("settle").FINISH


def build(template, scope):
    files = inputs(template, "release.sha256", TEMPLATE)
    read(scope / "SHA256SUMS", EVIDENCE)
    status = json.loads(read(scope / "postcheck.json",
                             "288b87f4a488e5208caebb5f034bae3db2c73f45353270f9c3fcba5ccfc72a5a"))
    snapshot = read(scope / "postcheck.inc", part("bind")._POSTCHECK).decode()
    job = "release/job.py"
    post = "release/post.py"
    original = "release/old.py"
    candidate = "release/new.py"
    prior = digest(files[original].encode())
    prior_job = digest(files[job].encode())
    files[original] = files[candidate]
    gateway = part("../window238/gateway")
    files[candidate] = gateway.transform(files[original].encode()).decode()
    files[job] = part("clock241").adapt(files[job])
    files = part("bind").adapt(files, snapshot, status)
    rollback = part("restore")
    once = rollback.once
    text = rollback.adapt(files[job])
    text = once(text, "ORIG=" + repr(prior), "ORIG=" + repr(gateway.BASE_SHA256))
    text = once(text, "NEW=" + repr(gateway.BASE_SHA256), "NEW=" + repr(gateway.RESULT_SHA256))
    # Recreate the exact isolated build before specializing its successor.
    for label in ("now", "time.time()"):
        text = once(text, "(" + label + "+310)", f"({label}+525)")
    text = part("generation").adapt(text)
    text = part("revoke").adapt(text)
    for label in ("now", "time.time()"):
        text = once(text, "(" + label + "+525)", f"({label}+{PREPARE+FINISH+10})")
    files[job] = text
    finish = "finish/finish.py"
    files[finish] = once(files[finish], "startup budget armed", "startup budget watch-ready armed")
    fragment = part("issue")
    raw = read(template / "issue.inc", fragment.SOURCE_SHA256).decode()
    prefix = files["controller.py"].removesuffix(raw)
    if prefix == files["controller.py"]:
        raise ValueError("controller and issue source mismatch")
    # Only the local, uncompressed size grows. The compressed transport bound
    # and exact round trip still apply.
    prefix = once(prefix, "len(raw) < 262144", "len(raw) < 327680")
    prefix = once(prefix, "max_length=262144", "max_length=327680")
    files["controller.py"] = prefix + fragment.adapt(
        raw, status["data"]["generation"], PREPARE, FINISH)
    files = part("settle").adapt(files, once)
    files[post] = once(files[post], prior_job, digest(files[job].encode()))
    for name in files:
        if name.endswith(".py"):
            compile(files[name], name, "exec", dont_inherit=True)
    data = {name: content.encode() for name, content in files.items()}
    manifest = "".join(f"{digest(data[name])}  {name}\n" for name in sorted(data)).encode()
    return data, manifest
