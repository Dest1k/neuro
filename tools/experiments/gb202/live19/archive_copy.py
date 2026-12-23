"""Stable local archive validation for SCALE26."""
import hashlib
import os


def checked_copy(path, st, digest):
    """Hash the pinned archive copy. Reading can change atime alone."""
    def identity(s):
        return (s.st_dev, s.st_ino, s.st_uid, s.st_gid, s.st_mode, s.st_nlink,
                s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    original = identity(st)
    if st.st_mode != 0o100600 or st.st_nlink != 1 or st.st_uid != os.getuid():
        raise ValueError("copy metadata")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if identity(os.fstat(fd)) != original:
            raise ValueError("copy replaced")
        data = stream.read(st.st_size + 1)
        if len(data) != st.st_size or identity(os.fstat(fd)) != original:
            raise ValueError("copy changed")
    actual = hashlib.sha256(data).hexdigest()
    if actual != digest or identity(path.lstat()) != original:
        raise ValueError("copy digest")
    return actual
