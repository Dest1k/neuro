"""Insert identical full-cycle timers in private copies of the batch engine."""
import sys
from pathlib import Path


def replace_one(source, anchor, updated):
    if source.count(anchor) != 1:
        raise ValueError(f"review BATCHWIDTH19 fixture at {anchor}")
    return source.replace(anchor, updated)


def render(source):
    start = "const auto plan = ledger.claim(*ticket.job, options.reserve_group, bool(options.scan_batch));"
    finish = "ledger.finish(plan.series, index, outcome_of(result.status));"
    count = "count = std::min({batch_limit, pearl::max_attempts - plan.index,"
    both = '#include "cycle.hpp"\n' + source
    both = replace_one(both, start, "width19::before_claim();\n                " + start)
    both = replace_one(both, finish, finish + "\n                    width19::after_finish();")
    single = replace_one(both, count, count.replace("batch_limit", "std::uint32_t{1}"))
    return both, single


if __name__ == "__main__":
    stock, narrow = render(Path(sys.argv[1]).read_text())
    output = Path(sys.argv[2])
    (output / "width32.cpp").write_text(stock)
    (output / "width1.cpp").write_text(narrow)
