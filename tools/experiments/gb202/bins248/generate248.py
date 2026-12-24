# SPDX-License-Identifier: MIT
"""Extend generated PROFILE212 sources in a separate, opt-in build directory."""
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "profile212"
PINS = {
    "fleet146_ledger.cpp": "8c483ad749ec44f1eaf311c97a9dc0f64a9b205cd933108133b041d2b400ac56",
    "fleet146_engine.cpp": "73bd63e5cab67e77f8a1dc6fd1c681dabf38bb255178481a5f80f0302ad33448",
    "fleet146_gate.cpp": "4a7e09599e3fa41f89fa91b74e648a2991297b68e601e3f32fa827be94d797a5",
    "profile212_job.cpp": "e25b5375a2f0d9294b24c4ecd420e97c4bb6e5d2b3f98963ab30d3f9fbd4dc23",
    "profile212_cuda.cu": "75baa8e7bf34243555a186be3226d01e2c835aee60a74c9a97beec7a232d381b",
}
HEADERS = {
    "stages.hpp": "e5122155e7ffba0833a5ba5b66e5652d2b0e2d679a02c17ab4d90962772c263b",
    "stage_probe.hpp": "4b8dbb51ebd863732799b73d2c6f024fda3018a96fc192b0d32318d74d074f6a",
}


def checked(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"review BINS248 call boundaries in {path.name}")
    return data.decode("utf-8")


def once(src, anchor, replacement):
    if src.count(anchor) != 1:
        raise ValueError(f"expected exactly one {anchor}")
    return src.replace(anchor, replacement)


def stages(src):
    src = once(src, '#include <cstdio>', '#include <cstdio>\n#include "journal248.hpp"')
    src = once(src, '#undef DECLARE', '#undef DECLARE\n    ::bins248::Journal journal;')
    end = r"std::fputc('\n', stdout);"
    return once(src, end, end + "\n        journal.print(first, last, issued, tiles);")


def ledger(src):
    # Tag the actual ledger calls, including errors and discards. drain.finish
    # and gate.finish are engine events and do not enter these scopes.
    for site, signature in (
        ("claim", "MinerPlan MinerLedger::claim(const Job& job, bool precover_new, bool precover_window) {"),
        ("reserve", "void MinerLedger::reserve_attempt(std::uint64_t series_id, std::uint32_t index, bool reserve_group) {"),
        ("finish", "void MinerLedger::finish(std::uint64_t series_id, std::uint32_t index, AttemptOutcome outcome) {"),
    ):
        src = once(src, signature, signature + "\n    ::bins248::Bind owner248("
                   f"::profile212::current->journal.site, ::bins248::Site::{site});")
    for field in ("rewrite", "file_sync", "directory_sync"):
        context = "auto& s248 = *::profile212::current;\n        auto& j248 = s248.journal;\n        "
        if field == "rewrite":
            context += "::bins248::Bind writing248(j248.inside, true);\n        "
            part = "j248.row().rewrite"
        else:
            part = f"j248.inside ? j248.row().{field} : j248.row().external_{field}"
        src = once(src, f"PROFILE212_SCOPE({field});",
                   context + f"::bins248::Sample record248(s248.{field}, {part});")
    return src


def generate(build):
    generated = {name: checked(build / name, digest) for name, digest in PINS.items()}
    headers = {name: checked(BASE / name, digest) for name, digest in HEADERS.items()}
    # Do not place a shadow stages.hpp alongside the original translation
    # units. Only this build variant puts the private directory first.
    dest = build / "bins248-src"
    if (build / "stages.hpp").is_file() or dest.is_symlink():
        raise ValueError("use an isolated build")
    dest.mkdir(exist_ok=True)
    outputs = {
        "bins248_ledger.cpp": ledger(generated["fleet146_ledger.cpp"]),
        "stages.hpp": stages(headers["stages.hpp"]),
        "journal248.hpp": (HERE / "journal248.hpp").read_text(),
        "stage_probe.hpp": headers["stage_probe.hpp"],
    }
    for name, text in outputs.items():
        path = dest / name
        if path.is_symlink() or (path.exists() and path.stat().st_nlink != 1):
            raise ValueError("expected private sources")
        if not path.exists() or path.read_bytes() != text.encode():
            path.write_text(text)


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
