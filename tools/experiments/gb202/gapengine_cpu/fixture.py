"""Import exact helpers from the pinned test without main, TCP fixtures or other tests."""

import hashlib
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_bytes()
assert (
    hashlib.sha256(source).hexdigest()
    == "0e86b35ddcab3b7672ac665faddea6f5319674e3f9904d5b8aaee3dc7a8d584c"
)
text = source.decode()


def section(start, end):
    assert text.count(start) == 1 and text.count(end) == 1
    return text[text.index(start) : text.index(end)]


pre = section("// SPDX-License-Identifier: MIT", "#ifdef _WIN32\n#ifndef NOMINMAX")
out = (
    pre
    + section("namespace {\nnamespace fs", "std::size_t checks = 0;")
    + section("std::string header_hex()", "struct Gate {")
    + section("EngineOptions options()", "struct StopJoin {")
    + section("int report_field(", "void series_and_overhead(")
    + "} // namespace\n"
)
assert (
    "class ScriptPool final" in out
    and "miss_result(" in out
    and "tcp_framing(" not in out
)
dest = Path(sys.argv[2])
dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
dest.write_text(out)
