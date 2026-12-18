"""Prevent socket use by test binaries. Any matched syscall kills the entire test."""

import ctypes
import os
import resource
import sys
from pathlib import Path

assert __debug__
sc = ctypes.CDLL("libseccomp.so.2")
sc.seccomp_init.restype = ctypes.c_void_p
ctx = ctypes.c_void_p(sc.seccomp_init(0x7FFF0000))
assert ctx
for name in (
    "socket",
    "socketpair",
    "connect",
    "bind",
    "listen",
    "accept",
    "accept4",
    "sendto",
    "sendmsg",
    "sendmmsg",
    "recvfrom",
    "recvmsg",
    "recvmmsg",
    "getpeername",
    "getsockname",
    "setsockopt",
    "getsockopt",
    "shutdown",
    "io_uring_setup",
    "io_uring_enter",
    "io_uring_register",
):
    nr = sc.seccomp_syscall_resolve_name(name.encode())
    if nr < 0 or sc.seccomp_rule_add(ctx, ctypes.c_uint32(0x80000000), nr, 0) != 0:
        raise RuntimeError(name)
if sc.seccomp_load(ctx) != 0:
    raise RuntimeError("seccomp")
sc.seccomp_release(ctx)
os.closerange(3, resource.getrlimit(resource.RLIMIT_NOFILE)[0])
assert "Seccomp:\t2" in Path("/proc/self/status").read_text().splitlines()
os.execve(
    sys.argv[1],
    sys.argv[1:],
    {
        "PATH": "/usr/bin:/bin",
        "HOME": str(Path("tmp").resolve()),
        "TMPDIR": str(Path("tmp").resolve()),
        "CUDA_VISIBLE_DEVICES": "",
        "LC_ALL": "C",
    },
)
