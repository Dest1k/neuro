# SPDX-License-Identifier: MIT
"""Read only the detached READ269 fixture, under the operator's outer timeout.

No live path, publication, policy updates or saved rule text. The command-line
and library arms both require the complete read and the same exact validator.
"""
import ctypes as ct
import os
import selectors
import subprocess
from time import perf_counter_ns as clock

TAG = "neuroprobe269"
PLAIN = ("/usr/sbin/nft", "list", "table", "ip", TAG)
LIB = "/usr/lib/x86_64-linux-gnu/libnftables.so.1"
LIMIT = 65536


def _cli():
    with selectors.DefaultSelector() as selector:
        start = clock()
        with subprocess.Popen(PLAIN, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, bufsize=0) as child:
            launched = clock()
            try:
                selector.register(child.stdout, selectors.EVENT_READ)
                raw = bytearray()
                readable = last = None
                deadline = start + 3_000_000_000
                while True:
                    left = deadline - clock()
                    if left <= 0 or not selector.select(left / 1e9):
                        raise TimeoutError("read deadline")
                    if readable is None:
                        readable = clock()
                    part = os.read(child.stdout.fileno(), LIMIT + 1 - len(raw))
                    stamp = clock()
                    if not part:
                        eof = stamp
                        break
                    raw.extend(part)
                    if len(raw) > LIMIT:
                        raise ValueError("oversized listing")
                    last = stamp
                # A blocking reap after EOF avoids attributing polling sleeps
                # to the producer. The operator bounds the entire process group.
                status = child.wait()
                end = clock()
                if status or last is None or end >= deadline:
                    raise RuntimeError("incomplete command")
            except BaseException:
                child.kill()
                child.wait()
                raise
    return raw, dict(mode="plain", launch_ns=launched-start, readable_ns=readable-start,
                     last_data_ns=last-start, eof_ns=eof-start, listed_ns=end-start)


def _load():
    lib = ct.CDLL(LIB)
    ptr = ct.c_void_p
    for name, result, args in (
        ("nft_ctx_new", ptr, [ct.c_uint32]),
        ("nft_ctx_free", None, [ptr]),
        ("nft_ctx_buffer_output", ct.c_int, [ptr]),
        ("nft_ctx_buffer_error", ct.c_int, [ptr]),
        ("nft_ctx_get_output_buffer", ct.c_char_p, [ptr]),
        ("nft_ctx_get_error_buffer", ct.c_char_p, [ptr]),
        ("nft_run_cmd_from_buffer", ct.c_int, [ptr, ct.c_char_p]),
    ):
        func = getattr(lib, name)
        func.restype, func.argtypes = result, args
    return lib


def _buffered(lib):
    # Load the library once, but allocate a fresh context for every listing.
    command = b"list table ip neuroprobe269\n"
    start = clock()
    ctx = lib.nft_ctx_new(0)
    if not ctx:
        raise RuntimeError("no context")
    try:
        if lib.nft_ctx_buffer_error(ctx) or lib.nft_ctx_buffer_output(ctx):
            raise RuntimeError("buffer unavailable")
        prepared = clock()
        status = lib.nft_run_cmd_from_buffer(ctx, command)
        returned = clock()
        if status or lib.nft_ctx_get_error_buffer(ctx):
            raise RuntimeError("library diagnostic")
        raw = lib.nft_ctx_get_output_buffer(ctx)  # c_char_p copies before free
        copied = clock()
        if not raw or len(raw) > LIMIT:
            raise RuntimeError("invalid output")
    finally:
        lib.nft_ctx_free(ctx)
    end = clock()
    return raw, dict(mode="library", prepared_ns=prepared-start, returned_ns=returned-start,
                     copied_ns=copied-start, listed_ns=end-start)


def measure(source, match, *, original_netns, min_remaining_ms):
    """Call only in the same disposable loopback-only setup as READ269."""
    if (type(min_remaining_ms) is not int or min_remaining_ms <= 0
            or not isinstance(original_netns, str) or not original_netns.startswith("net:[")
            or os.readlink("/proc/self/ns/net") == original_netns
            or not source.startswith(f"create table ip {TAG}\n")):
        raise ValueError("need a detached synthetic fixture")
    rows = []
    lib = None
    load_ns = None
    for mode in ("plain", "library", "library", "plain") * 3:
        if mode == "library":
            if lib is None:
                start = clock()
                try:
                    lib = _load()
                except (OSError, AttributeError):
                    return dict(rows=rows, reason="library_unavailable")
                load_ns = clock()-start
            try:
                raw, row = _buffered(lib)
            except RuntimeError:
                return dict(rows=rows, reason="library_error", load_ns=load_ns)
        else:
            raw, row = _cli()
        start = clock()
        try:
            ok = match(source, raw.decode().strip(), min_remaining_ms=min_remaining_ms,
                       version="1.0.9") is True
        except ValueError:
            ok = False
        row.update(match_ns=clock()-start, matched=ok)
        rows.append(row)
        if not ok:
            return dict(rows=rows, reason="mismatch", load_ns=load_ns)
    return dict(rows=rows, reason="complete", load_ns=load_ns)
