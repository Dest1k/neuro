"""Build only the opt-in CPU experiment from the current ledger implementation."""
import sys
from pathlib import Path


def one(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"ledger fixture needs review at {old!r}")
    return text.replace(old, new)


def render(text):
    # Reuse the very same record encoder for the forecast and actual checkpoint.
    start = text.index("        const Hash hash = mix(body.data(), body.size());", text.index("    void rewrite("))
    end = text.index("        const auto temp =", start)
    encode = text[start:end]
    text = one(text, encode, "        auto record = encode_record(body);\n")
    text = one(text, "struct MinerLedger::Impl {", """
static auto encode_record(const std::vector<std::uint8_t>& body) {
""" + encode + """
    return record;
}
#include "stagefile18.inc"
#include "forecast.inc"

struct MinerLedger::Impl {""")
    # Keep the ledger lock through join and unlink. A crash can leave a
    # temporary file, but the committed checkpoint is the only input.
    text = one(text, "    State state;\n    std::set<int> archived_requests;", """
    std::unique_ptr<StageFile> staged;
#if defined(STAGEFLOW31) || defined(STAGEWORKER32) || (defined(STAGEDEFER30) && STAGEDEFER30)
#include "defer.inc"
#endif
    State state;
    std::set<int> archived_requests;""")
    text = one(text, "        lock_exclusive(lock.fd);", """        lock_exclusive(lock.fd);
        require(::unlink((journal.string() + ".stage18").c_str()) == 0 || errno == ENOENT,
                "cannot remove abandoned stage");""")
    text = one(text, """            write_new_file(temp, record.data(), record.size());
            replace_file(temp, path);""", """            auto pending = std::move(staged);
            const bool published_stage = pending && pending->publish(record);
#ifndef STAGEWORKER29
            if (published_stage) ++matches;
            else if (pending) ++fallbacks;
#endif
            if (!published_stage) {
                write_new_file(temp, record.data(), record.size());
                replace_file(temp, path);
            }
#if defined(STAGEWORKER32) || (defined(STAGEDEFER30) && STAGEDEFER30)
            arm_forecast(group, from, precover_window);
#else
#ifdef STAGEFLOW31
            if (defer_next) arm_forecast(group, from, precover_window);
            else
#endif
            if (predict_next && group && !from && !precover_window) {
                staged = forecast(state, path, group);
#ifdef STAGEFLOW31
                if (staged) ++claim_starts;
#endif
            }
#endif""")
    covered = """    if (outcome == AttemptOutcome::miss && impl_->covered_series == series_id &&
        index >= impl_->covered_from) {"""
    text = one(text, covered, covered + """
#if defined(STAGEFLOW31)
        if (defer_next && index == 0) {
            const bool had_stage = bool(impl_->staged);
            impl_->start_forecast(series_id, index);
            if (!had_stage && impl_->staged) ++miss_starts;
        }
#elif defined(STAGEWORKER32) || (defined(STAGEDEFER30) && STAGEDEFER30)
        impl_->start_forecast(series_id, index);
#endif""")
    return "#include <future>\n" + text


if __name__ == "__main__":
    Path(sys.argv[2]).write_text(render(Path(sys.argv[1]).read_text()))
