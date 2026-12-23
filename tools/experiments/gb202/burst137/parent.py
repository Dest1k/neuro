# SPDX-License-Identifier: MIT
"""One child of the existing supervisor. No admission, retries, or device selection."""
import hashlib
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys


def main():
    if len(sys.argv) != 7 or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise ValueError("isolated interpreter, mode, binary, digest private output and pair parameters required")
    mode, image, digest, scratch, first, second = sys.argv[1:]
    if mode in ("--simulate-cut", "--isolated-cut"):
        if first not in {"2", "4", "8", "16"} or second not in {str(n) for n in range(1, int(first))}:
            raise ValueError("invalid width or interruption point")
        mode = "--simulate" if mode == "--simulate-cut" else "--isolated-pair"
        name = "cut138_host" if mode == "--simulate" else "cut138"
    else:
        if ((first == "1") == (second == "1") or
                not {first, second} <= {"1", "2", "4", "8", "16"}):
            raise ValueError("invalid width pair")
        name = {"--simulate": "burst137_host", "--isolated-pair": "burst137"}[mode]
    binary, path = Path(image), Path(scratch)
    if (not binary.is_absolute() or binary.name != name or binary.resolve(strict=True) != binary
            or not binary.is_file() or not path.is_absolute() or path.parent.resolve() != path.parent
            or os.path.lexists(path) or not path.parent.is_dir()):
        raise ValueError("unexpected path")
    directory = path.parent.stat()
    if directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) != 0o700:
        raise ValueError("private scratch parent required")
    if mode == "--isolated-pair":
        st = binary.stat()
        if (os.geteuid() == 0 or os.getuid() != os.geteuid() or st.st_uid != 0
                or st.st_mode & 0o6022 or "BUFFER17_FAULT" in os.environ):
            raise ValueError("expected protected executable and unprivileged worker")
    if hashlib.sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("wrong binary")
    fd = int(os.environ["NEURO_BC_EXIT_FD"])
    if fd < 3 or str(fd) != os.environ["NEURO_BC_EXIT_FD"]:
        raise ValueError("observer required")
    with socket.socket(fileno=fd) as peer:
        if peer.family != socket.AF_UNIX or peer.type != socket.SOCK_SEQPACKET:
            raise ValueError("observer channel")
        # Child output goes directly to the outer bounded capture. Keep both
        # processes alive through the worker's D/E exchange. No shell or fork loop.
        worker = subprocess.Popen([binary, mode, path, first, second], stdin=subprocess.DEVNULL, pass_fds=(fd,))
    return worker.wait()


if __name__ == "__main__":
    sys.exit(main())
