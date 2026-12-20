"""Offline PAIR7 verification of the signed Ubuntu curl package and measured file."""

from hashlib import sha256
import io
import json
import lzma
import os
from pathlib import Path
import re
import subprocess
import tarfile


VERSION = "8.5.0-2ubuntu10.17"
RELEASE = "df87ee63b43c05b0f26fb0ed088a37e9b7e927ee667d4c3934e399ded20470f5"
SIGNER = "F6ECB3762474EDA9D21B7022871920D1991BC93C"
DEB = "b981dd27b940902363c8d29a508971b0158e910c80600fed8b4067bad7c52faa"
BINARY = "52d94698e64cbcfc0e2432e7c54d324e5bac268ba0e559856fa7322e5a4e8fc1"


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _read(path, limit, digest=None):
    _require(path.resolve(strict=True) == path.absolute() and path.is_file(), "evidence path")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _require(len(raw) <= limit, "evidence size")
    if digest is not None:
        _require(sha256(raw).hexdigest() == digest, "evidence digest")
    return raw


def _run(args, data):
    # Feed the exact bytes verified in memory. Never unpack files onto the host.
    # dpkg-deb needs a seekable input for both control and data archives.
    with os.fdopen(os.memfd_create("reference"), "w+b") as stream:
        stream.write(data)
        stream.seek(0)
        return subprocess.run(args, stdin=stream, capture_output=True, check=True, timeout=10,
                              env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}).stdout


def _field(text, key):
    value, = re.findall(r"^" + re.escape(key) + r": (.+)$", text, re.M)
    return value


def _member(package, option, name):
    payload = _run(["/usr/bin/dpkg-deb", option, "-"], package)
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
        item, = (m for m in archive if m.name.removeprefix("./") == name)
        _require(item.isfile() and item.uid == item.gid == 0, "package member")
        data = archive.extractfile(item).read()
        _require(len(data) == item.size, "member size")
        return item, data


def verify(directory: Path, effect: Path) -> str:
    """Return the curl SHA-256 only for the captured signed release and matching observation."""
    release = _read(directory / "noble-security-InRelease", 1 << 20, RELEASE)
    status = _run(["/usr/bin/gpgv", "--status-fd", "1", "--keyring",
                   "/usr/share/keyrings/ubuntu-archive-keyring.gpg", "-"], release)
    keys = re.findall(rb"^\[GNUPG:\] VALIDSIG ([A-F0-9]+) ", status, re.M)
    _require(keys == [SIGNER.encode()], "archive signer")
    text = release.decode()
    _require(_field(text, "Suite") == "noble-security" and _field(text, "Origin") == "Ubuntu",
             "release identity")
    (index_sha, length), = re.findall(
        r"^ +([0-9a-f]{64}) +([0-9]+) +main/binary-amd64/Packages\.xz$", text, re.M)
    index = _read(directory / "noble-security-Packages.xz", int(length), index_sha)
    _require(len(index) == int(length), "index length")
    entries = lzma.decompress(index, format=lzma.FORMAT_XZ).decode().split("\n\n")
    entry, = (p for p in entries if p.startswith("Package: curl\n")
              and _field(p, "Version") == VERSION and _field(p, "Architecture") == "amd64")
    _require(_field(entry, "Filename") == f"pool/main/c/curl/curl_{VERSION}_amd64.deb"
             and _field(entry, "SHA256") == DEB, "package identity")
    size = int(_field(entry, "Size"))
    package = _read(directory / "reference.deb", size, DEB)
    _require(len(package) == size, "package length")
    _, control = _member(package, "--ctrl-tarfile", "control")
    for key in ("Package", "Architecture", "Version"):
        _require(_field(control.decode(), key) == _field(entry, key), "package control")
    item, binary = _member(package, "--fsys-tarfile", "usr/bin/curl")
    digest = sha256(binary).hexdigest()
    _require(digest == BINARY and item.mode == 0o755, "unexpected packaged curl")
    observed = json.loads(_read(effect, 1 << 20))["data"]
    _require(all(observed[k] is True for k in ("same", "package_ok", "dpkg_match", "root_owned")),
             "unstable file or package state")
    expected = dict(version=VERSION, owner="curl: /usr/bin/curl", deb_sha=[DEB],
                    mode=oct(item.mode), size=item.size, mtime=item.mtime, sha=digest)
    _require(all(observed[k] == v for k, v in expected.items()), "installed curl differs")
    return digest
