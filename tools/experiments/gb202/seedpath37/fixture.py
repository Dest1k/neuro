"""Instrument the same replay edge in two throwaway ROLLCOST14 builds."""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED = HERE.parent / "zeroseed55"


def patched(source, patch):
    return subprocess.run(
        ["patch", "--batch", "--fuzz=0", "--forward", "-s", "-o", "-", str(source)],
        input=patch.read_text(),
        text=True,
        capture_output=True,
        check=True,
    ).stdout


def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"source changed: {before}")
    return text.replace(before, after)


def generate(adapter, out):
    out.mkdir(parents=True, exist_ok=True)
    (out / "probe.cpp").write_text(
        patched(HERE.parent / "rollcost14/probe.cpp", HERE / "probe.patch")
    )
    # Count only the success branches, after root comparison. No changes to the control callbacks.
    reset = (SEED / "reset.inc").read_text()
    for indent, code in ((12, 2), (8, 1)):
        line = "\n" + " " * indent + "seed.valid = true;"
        reset = once(reset, line, line + f" seedpath37_success({code});")
    (out / "reset.inc").write_text(reset)
    for name, body in (
        ("stock", adapter.read_text()),
        ("seed", patched(adapter, SEED / "adapter.patch")),
    ):
        header = """extern "C" void seedpath37_success(int);
extern "C" void seedpath37_clear(bool);
extern "C" void seedpath37_ready();
"""
        # A controlled narrow v3 transition only. The first cold panel is not a transition.
        point = "\n        clear_mutations(cache, dirty);"
        body = once(
            body,
            point,
            point
            + """
        seedpath37_clear(cache.attempt == max_attempts - 1 && request.attempt_index == 0 &&
                         request.cert_version == 3 && request.defer_a_noise &&
                         request.narrow_deferred && request.shape.rows == 1536 &&
                         request.shape.cols == 5120 && static_cast<bool>(control));""",
        )
        mark = "    cache.stamp = next_signal_stamp++;"
        body = once(body, mark, mark + "\n    if (incremental) seedpath37_ready();")
        (out / (name + ".cpp")).write_text(header + body)


if __name__ == "__main__":
    generate(*map(Path, sys.argv[1:]))
