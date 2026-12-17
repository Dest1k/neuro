"""Structural matrix openings for offline tests. No cryptographic validity."""

import base64
import gzip
import struct


def fake_proof(marker, rows, cols, *, b_count=16, b_marker=2):
    raw = bytearray(struct.pack("<4Q", rows, cols, 4096, 128))
    for extent, selected, root in ((rows, 8, marker), (cols, b_count, b_marker)):
        leaves = selected * 4
        raw += struct.pack("<Q", leaves)
        raw += (struct.pack("<Q", 1024) + bytes(1024)) * leaves
        raw += struct.pack("<Q", leaves)
        raw += struct.pack(f"<{leaves}Q", *range(leaves))
        raw += struct.pack("<Q32sQQ", extent * 4, bytes([root]) * 32, 0, selected)
        raw += struct.pack(f"<{selected}Q", *range(selected))
    return base64.b64encode(gzip.compress(raw, mtime=0))
