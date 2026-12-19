"""Bounded flat transfer for a private staging directory. No transport or launcher."""

import base64
import ctypes
import fcntl
import hashlib
import os
import re
import stat
from contextlib import contextmanager


def require(condition):
    if not condition:
        raise ValueError("invalid transfer")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(files):
    return {name: (len(data), digest(data)) for name, data in files.items()}


def validate(spec):
    require(0 < len(spec) <= 32)
    for name, (length, sha) in spec.items():
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,127}", name))
        require(
            type(length) is int and length > 0 and re.fullmatch(r"[0-9a-f]{64}", sha)
        )
    total = sum(v[0] for v in spec.values())
    require(total <= 620000)
    return total


def encode(files):
    spec = manifest(files)
    validate(spec)
    return spec, base64.b64encode(b"".join(files.values()))


def decode(spec, data):
    total = validate(spec)
    require(len(data) == 4 * ((total + 2) // 3))
    raw = base64.b64decode(data, validate=True)
    require(len(raw) == total)
    files = {}
    offset = 0
    for name, (size, sha) in spec.items():
        block = raw[offset : offset + size]
        require(digest(block) == sha)
        files[name] = block
        offset += size
    return files


def _identity(st):
    return (st.st_dev, st.st_ino)


def _check(st, mode, owner):
    require(st.st_uid == owner and st.st_gid == os.getegid() and st.st_mode == mode)


def _home(path, owner):
    require(path.is_absolute() and path.parent.resolve(strict=True) == path.parent)
    st = path.parent.stat()
    require(st.st_uid == owner and not st.st_mode & 0o022)


def _same(path, fd, owner):
    st = os.fstat(fd)
    _check(st, stat.S_IFDIR | 0o700, owner)
    require(_identity(st) == _identity(path.lstat()))


@contextmanager
def _locked(path, owner):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _same(path, fd, owner)
        yield fd
    finally:
        os.close(fd)


def _inspect(fd, owner, spec):
    require(set(os.listdir(fd)) == set(spec))
    stamps = {}
    for name, (size, sha) in spec.items():
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        _check(st, stat.S_IFREG | 0o600, owner)
        require(st.st_nlink == 1 and st.st_size == size)
        with open(
            name, "rb", opener=lambda n, f: os.open(n, f | os.O_NOFOLLOW, dir_fd=fd)
        ) as src:
            require(os.fstat(src.fileno()) == st)
            require(digest(src.read(size + 1)) == sha)
        stamps[name] = _identity(st)
    return stamps


def _discard(path, fd, owner, stamps):
    _same(path, fd, owner)
    require(set(os.listdir(fd)) == set(stamps))
    for name, stamp in stamps.items():
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        _check(st, stat.S_IFREG | 0o600, owner)
        require(st.st_nlink == 1 and _identity(st) == stamp)
    for name in stamps:
        os.unlink(name, dir_fd=fd)
    _same(path, fd, owner)
    path.rmdir()


def _publish(source, target):
    # Linux RENAME_NOREPLACE. A concurrent empty directory is also a collision.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        raise OSError(ctypes.get_errno(), "publish")


def _sync(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def pending(path, ticket):
    require(re.fullmatch("[0-9a-f]{32}", ticket))
    return path.with_name("." + path.name + "." + ticket)


def place(path, ticket, owner, spec, data):
    """Check all bytes before mkdir. Publish only one fully verified tree."""
    files = decode(spec, data)
    _home(path, owner)
    require(not os.path.lexists(path))
    temp = pending(path, ticket)
    temp.mkdir(mode=0o700)
    stamps = {}
    with _locked(temp, owner) as fd:
        try:
            for name, content in files.items():
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
                with os.fdopen(os.open(name, flags, 0o600, dir_fd=fd), "wb") as dst:
                    stamps[name] = _identity(os.fstat(dst.fileno()))
                    require(dst.write(content) == len(content))
                    dst.flush()
                    os.fsync(dst.fileno())
            os.fsync(fd)
            require(_inspect(fd, owner, spec) == stamps)
            _same(temp, fd, owner)
            _publish(temp, path)
        except Exception:
            _discard(temp, fd, owner, stamps)
            _sync(path.parent)
            raise
        _sync(path.parent)
        _same(path, fd, owner)
        return list(_identity(os.fstat(fd)))


@contextmanager
def checked(path, owner, spec, identity=None):
    """Check the complete private manifest under the same advisory lock."""
    validate(spec)
    _home(path, owner)
    with _locked(path, owner) as fd:
        if identity is not None:
            require(list(_identity(os.fstat(fd))) == identity)
        stamps = _inspect(fd, owner, spec)
        _same(path, fd, owner)
        yield fd, stamps


def remove_checked(path, owner, spec, identity=None):
    with checked(path, owner, spec, identity) as (fd, stamps):
        _discard(path, fd, owner, stamps)
        _sync(path.parent)


def verified(state, expected):
    """Run the unchanged checks in order. Never return exception text or raw readings."""
    stage = "expected"
    try:
        require(__debug__ and state["load"]() == expected)
        state["expected"] = expected
        stage = "payload"
        state["payload"]()
        stage = "environment"
        require(state["verify_environment"]()["access"] is True)
        stage = "idle"
        state["idle"]()
        stage = "package"
        require(state["package"]().preflight()["old_verified"] is True)
        stage = "demand"
        state["clear26"](state["demand"]())
    except Exception:  # noqa: BLE001 - reject every check failure without leaking guest data
        return {"ok": False, "stage": stage}
    return {"ok": True, "stage": "verified"}
