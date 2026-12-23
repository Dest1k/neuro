# SPDX-License-Identifier: MIT
"""Instrument only the regenerated BOUNDED193 copies in the diagnostic build."""
from pathlib import Path
import sys
from generate_compute import source, mark, block


def timed(lines, start, end, name, var):
    expr = "".join(lines[start:end+1]).strip().split(" = ", 1)[1]
    pad = lines[start].split("const ")[0]
    lines[start] = (f"{pad}const auto {var} = [&] {{\n"
                    f"{pad}    PROFILE212_SCOPE({name});\n"
                    f"{pad}    return {expr}\n{pad}}}();\n")
    for pos in range(start+1, end+1):
        lines[pos] = ""


def engine(lines):
    lines[223] = "    profile212::Window probe;\n" + lines[223]
    lines[285] = ("                profile212::Iteration sample(probe);\n"
                  "                PROFILE212_SCOPE(loop);\n" + lines[285])
    block(lines, 286, 286, "grant_wait")
    mark(lines, 290, "job_wait")
    timed(lines, 301, 301, "claim", "plan")
    mark(lines, 307, "queue")
    block(lines, 325, 326, "permission")
    mark(lines, 328, "series")
    block(lines, 389, 390, "reserve")
    timed(lines, 467, 468, "run_batch", "results")
    block(lines, 489, 490, "drain_finish")
    mark(lines, 493, "confirmation")
    block(lines, 511, 516, "settle")
    lines[519] += "                    probe.complete(issued, published ? tiles : 0);\n"
    lines[855] += "    probe.stats.print();\n"


def gate(lines):
    timed(lines, 159, 159, "receive", "n")
    block(lines, 169, 169, "accept")
    block(lines, 178, 178, "renew")
    block(lines, 180, 180, "poll")
    mark(lines, 505, "refresh")
    mark(lines, 629, "panel")


def ledger(lines):
    mark(lines, 792, "rewrite")
    block(lines, 592, 592, "file_sync")
    block(lines, 599, 599, "directory_sync")


def main(out):
    for fn, pin in (
        (engine, "8589c00bc5ba4a0b83b06b10713cb543e092f5e72a0ba5cbf0d4d1e49f3bf6be"),
        (gate, "da23b894435f26d80c190f2b96d12292d2d2723531a4f94697774342e0c937f4"),
        (ledger, "a1cecf5aae0e933ab364d83cda97cb4ee090a053ba619f94d1eef56736248925"),
    ):
        path = out / f"fleet146_{fn.__name__}.cpp"
        lines = source(path, pin)
        fn(lines)
        path.write_text("".join(lines))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
