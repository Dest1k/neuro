# SPDX-License-Identifier: MIT
"""Instrument the two native BOUNDED193 translation units in a separate build."""

import argparse
from hashlib import sha256
from pathlib import Path


def source(path, expected):
    # Scope boundaries below are one-based, inclusive lines in these exact inputs.
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"review PROFILE212 boundaries for changed source: {path}")
    lines = ["", *raw.decode("utf-8").splitlines(keepends=True)]
    lines[1] += '#include "stages.hpp"\n'
    return lines


def indent(line):
    return line[:len(line) - len(line.lstrip())]


def mark(lines, start, name):
    """Use an existing lexical scope."""
    lines[start] = f"{indent(lines[start])}PROFILE212_SCOPE({name});\n" + lines[start]


def block(lines, start, end, name, *, conditional=False):
    """Limit a timer to complete statements, retaining any single-statement if."""
    pad = indent(lines[start])
    if conditional:
        lines[start - 1] = lines[start - 1].removesuffix("\n") + " {\n"
        mark(lines, start, name)
        lines[end] += indent(lines[start - 1]) + "}\n"
    else:
        for i in range(start, end + 1):
            lines[i] = "    " + lines[i]
        mark(lines, start, name)
        lines[start] = pad + "{\n" + lines[start]
        lines[end] += pad + "}\n"


def job(path):
    lines = source(path, "ea20f3908e0d3627acdb584264c5571651980bcde5727208ec43ccd89f08d476")
    # Preserve the C++17 prvalue initialization and both surrounding permitted()
    # calls. The interval includes request_for and ends before the second poll.
    lines[303] = """                auto prepared = [&] {
                    PROFILE212_SCOPE(prepare_zero_b);
                    return pearl::prepare_zero_b(request_for(bound, true));
                }();
"""
    block(lines, 349, 349, "winner_replay")
    mark(lines, 341, "winner_compute")  # Includes the winning coordinates check.
    mark(lines, 497, "winner_build")
    mark(lines, 504, "winner_verify")
    return "".join(lines)


def cuda(path):
    lines = source(path, "5dbd83b110810eef897507e16aeb8411481d46aec40a5288122e504be3d71a8b")
    # Host spans in scan_cuda_batch. A short batch still scans its final panel.
    block(lines, 485, 486, "batch_resident")
    mark(lines, 490, "batch_stage_alloc")
    block(lines, 501, 502, "batch_clear")
    block(lines, 511, 512, "batch_enqueue")
    block(lines, 528, 529, "batch_tail_scan", conditional=True)
    block(lines, 531, 532, "batch_index_copy", conditional=True)
    block(lines, 539, 539, "batch_sync")

    # enqueue_panel is shared by the batch and the replay. The noise launch
    # can also scan the preceding panel. Keep its stream dependency intact.
    block(lines, 370, 439, "signal_upload")
    block(lines, 440, 444, "noise_enqueue")
    mark(lines, 457, "bt_upload")
    block(lines, 464, 465, "fullk_enqueue")
    block(lines, 238, 238, "winner_index_sync")
    block(lines, 641, 641, "winner_download_sync")
    return "".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("build", type=Path)
    args = parser.parse_args()
    native = args.root / "native"
    outputs = {
        "profile212_job.cpp": job(native / "host/mining_job.cpp"),
        "profile212_cuda.cu": cuda(native / "cuda/mining_cuda.cu"),
    }
    for name, text in outputs.items():
        path = args.build / name
        data = text.encode("utf-8")
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)


if __name__ == "__main__":
    main()
