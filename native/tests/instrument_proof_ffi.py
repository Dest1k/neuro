"""Add test-only observations to pinned copies, retaining all original statements."""

import hashlib
import sys
from pathlib import Path

tracker = r"""
#include <chrono>
#include <cstdlib>
#include <ostream>
namespace pf_trace {
using Clock = std::chrono::steady_clock;
static_assert(Clock::is_steady);
struct Stamp { Clock::time_point t; const char* name; };
constexpr unsigned n = 40 * 18;
static Stamp data[n]{};
static unsigned used = 0;
// Only the main test thread reaches the C++ marks.
static inline void mark(const char* label) noexcept {
    const auto t = Clock::now();
    if (used == n) std::abort();
    data[used++] = Stamp{t, label};
}
void dump(std::ostream& out) {
    using namespace std::chrono;
    if (used != n) std::abort();
    for (const auto& m : data)
        out << "mark " << m.name << ' ' << duration_cast<nanoseconds>(m.t.time_since_epoch()).count() << '\n';
    // Empty consecutive marks, after all real measurements. No subtraction.
    used = 0;
    for (unsigned i = 0; i < n; ++i) mark("cal");
    for (const auto& m : data)
        out << "cal " << duration_cast<nanoseconds>(m.t.time_since_epoch()).count() << '\n';
}
}
"""

source, destination = map(Path, sys.argv[1:])
destination.mkdir(parents=True, exist_ok=True)


def edit(name, sha, inserts):
    src = source / name
    dst = destination / src.name
    raw = src.read_bytes()
    if dst.resolve() == src.resolve() or hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError(f"review diagnostic boundaries for {name} before building")
    edited = raw.decode("utf-8")
    for anchor, side, text in inserts:
        if edited.count(anchor) != 1:
            raise ValueError(f"ambiguous timing boundary {anchor}")
        pos = edited.index(anchor)
        if side == "after":
            pos = edited.index("\n", pos) + 1
        else:
            pos = edited.rindex("\n", 0, pos) + 1
        edited = edited[:pos] + text + "\n" + edited[pos:]
    dst.write_text(edited)


def m(anchor, side, label, indent=4):
    return anchor, side, " " * indent + 'pf_trace::mark("' + label + '");'


edit(
    "proof/pearl_proof.cpp",
    "6a43fb8f535ee6087a7cc8ee2797898454302fabaf1ee5c0281b93551529b643",
    [
        ("#include <vector>", "after", tracker),
        m(
            "    detail::validate_signals(request, input, deferred);",
            "before",
            "signals",
        ),
        m(
            "    pearl::Digest key{};\n    blake3_hasher hasher;",
            "before",
            "commitments",
        ),
        m("    pearl::Digest b_seed{}, a_seed{};", "before", "seeds"),
        m("    detail::validate_signals(request, input, deferred);", "after", "tile"),
        m("    std::vector<char> output(max_proof_b64_bytes", "before", "output"),
        m("    std::vector<char> output(max_proof_b64_bytes", "after", "build_error"),
        m("    const int status = cp_proof_build(", "before", "b_in"),
        m(
            "output.data(), output.size(), error.data(), error.size());",
            "after",
            "b_out",
        ),
        m("    const auto end = std::find(output.", "before", "string"),
        m("    preflight(result);", "before", "b_pre"),
        m(
            "    const auto bytes = decode_bounded(trim(proof_b64));",
            "after",
            "decoded",
        ),
        m("    preflight(result);", "after", "b_return"),
        m("    if (header.size() != pearl::header_bytes)", "before", "verify"),
        m("        detail::preflight(proof_b64);", "before", "v_pre", 8),
        m("        detail::preflight(proof_b64);", "after", "verify_error", 8),
        m("    const int status = cp_proof_verify(", "before", "v_in"),
        m(
            "static_cast<std::uint32_t>(cert_version), error.data(), error.size());",
            "after",
            "v_out",
        ),
    ],
)
edit(
    "tests/compact_proof_series.cpp",
    "10987e301ad90928273377208dd80e84cf468d899fc7331358d252d56f6fcbc0",
    [
        (
            "#include <stdexcept>",
            "after",
            "namespace pf_trace { void dump(std::ostream&); }",
        ),
        (
            "    return std::cout && std::cerr ? 0 : 1;",
            "before",
            "    pf_trace::dump(std::cerr);",
        ),
    ],
)
