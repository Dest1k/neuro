// SPDX-License-Identifier: MIT
// JSON formatter for the stamps168 totals. Pure function of its argument.

#include <string>

#include "stamps.cpp"

namespace {

void append_uint(std::string& out, std::uint64_t value) {
    char digits[24];
    std::size_t used = 0;
    do {
        digits[used++] = static_cast<char>('0' + value % 10);
        value /= 10;
    } while (value != 0);
    while (used != 0) out.push_back(digits[--used]);
}

void append_group(std::string& out, const stamps168::GroupTotals& group) {
    out += "{\"observations\":";
    append_uint(out, group.observations);
    out += ",\"rejected\":";
    append_uint(out, group.rejected);
    out += ",\"sum_ns\":[";
    for (std::size_t i = 0; i < group.sum_ns.size(); ++i) {
        if (i != 0) out.push_back(',');
        append_uint(out, group.sum_ns[i]);
    }
    out += "],\"sum_overflow_mask\":";
    append_uint(out, group.sum_overflow_mask);
    out += ",\"max_full_ns\":";
    append_uint(out, group.max_full_ns);
    out += ",\"mean_ns\":[";
    for (std::size_t i = 0; i < group.sum_ns.size(); ++i) {
        if (i != 0) out.push_back(',');
        const bool saturated = (group.sum_overflow_mask & (std::uint32_t{1} << i)) != 0;
        if (group.observations == 0 || saturated) {
            out += "null";
        } else {
            append_uint(out, group.sum_ns[i] / group.observations);
        }
    }
    out += "]}";
}

}  // namespace

namespace stamps168 {

std::string report(const Totals& totals) {
    std::string out;
    out += "{\"new_staging\":";
    append_group(out, totals.new_staging);
    out += ",\"existing_staging\":";
    append_group(out, totals.existing_staging);
    out += '}';
    return out;
}

}  // namespace stamps168

#if defined(REPORT171_TEST)

#include <iostream>

namespace {

bool check(bool ok, const char* message) {
    if (!ok) std::cerr << "REPORT171_TEST: " << message << '\n';
    return ok;
}

bool exact_report(const std::string& actual, const char* expected) {
    return actual == expected && actual.find('\n') == std::string::npos;
}

}  // namespace

int main() {
    bool ok = true;

    stamps168::Totals empty;
    const auto empty_text = stamps168::report(empty);
    ok = check(exact_report(
                   empty_text,
                   "{\"new_staging\":{\"observations\":0,\"rejected\":0,"
                   "\"sum_ns\":[0,0,0],\"sum_overflow_mask\":0,\"max_full_ns\":0,"
                   "\"mean_ns\":[null,null,null]},\"existing_staging\":{"
                   "\"observations\":0,\"rejected\":0,\"sum_ns\":[0,0,0],"
                   "\"sum_overflow_mask\":0,\"max_full_ns\":0,"
                   "\"mean_ns\":[null,null,null]}}"),
               "empty totals") && ok;

    stamps168::Totals one_saturated;
    one_saturated.new_staging.observations = 4;
    one_saturated.new_staging.rejected = 2;
    one_saturated.new_staging.sum_ns = {10, std::numeric_limits<std::uint64_t>::max(), 7};
    one_saturated.new_staging.sum_overflow_mask = 0x2u;
    one_saturated.new_staging.max_full_ns = 123;
    const auto saturated_text = stamps168::report(one_saturated);
    ok = check(exact_report(
                   saturated_text,
                   "{\"new_staging\":{\"observations\":4,\"rejected\":2,"
                   "\"sum_ns\":[10,18446744073709551615,7],"
                   "\"sum_overflow_mask\":2,\"max_full_ns\":123,"
                   "\"mean_ns\":[2,null,1]},\"existing_staging\":{"
                   "\"observations\":0,\"rejected\":0,\"sum_ns\":[0,0,0],"
                   "\"sum_overflow_mask\":0,\"max_full_ns\":0,"
                   "\"mean_ns\":[null,null,null]}}"),
               "one saturated sum") && ok;

    stamps168::Totals large;
    large.new_staging.observations = 3;
    large.new_staging.rejected = 9007199254740995ULL;
    large.new_staging.sum_ns = {18446744073709551615ULL, 6000000000000000000ULL,
                                1234567890123456789ULL};
    large.new_staging.sum_overflow_mask = 0;
    large.new_staging.max_full_ns = 18446744073709551615ULL;
    large.existing_staging.observations = 9007199254740993ULL;
    large.existing_staging.sum_ns = {18014398509481986ULL, 27021597764222979ULL, 0};
    large.existing_staging.max_full_ns = 9007199254740993ULL;
    const auto large_text = stamps168::report(large);
    ok = check(exact_report(
                   large_text,
                   "{\"new_staging\":{\"observations\":3,"
                   "\"rejected\":9007199254740995,"
                   "\"sum_ns\":[18446744073709551615,6000000000000000000,"
                   "1234567890123456789],\"sum_overflow_mask\":0,"
                   "\"max_full_ns\":18446744073709551615,"
                   "\"mean_ns\":[6148914691236517205,2000000000000000000,"
                   "411522630041152263]},\"existing_staging\":{"
                   "\"observations\":9007199254740993,\"rejected\":0,"
                   "\"sum_ns\":[18014398509481986,27021597764222979,0],"
                   "\"sum_overflow_mask\":0,\"max_full_ns\":9007199254740993,"
                   "\"mean_ns\":[2,3,0]}}"),
               "large exact integers") && ok;

    if (!ok) return 1;
    return 0;
}

#endif
