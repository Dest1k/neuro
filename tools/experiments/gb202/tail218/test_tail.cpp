// SPDX-License-Identifier: MIT
#include "neuro/miner_ledger.hpp"

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
std::size_t checks = 0;

void require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
    ++checks;
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto now = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        for (unsigned i = 0; i < 100; ++i) {
            auto path = fs::temp_directory_path() /
                        ("neuro-miner-ledger-" + std::to_string(now) + "-" + std::to_string(i));
            if (fs::create_directory(path)) {
                root = std::move(path);
                return;
            }
        }
        throw std::runtime_error("cannot allocate temporary test directory");
    }
    ~TemporaryDirectory() {
        std::error_code error;
        fs::remove_all(root, error);
    }
};

Job job(const std::string& id = "job-a") {
    Job value;
    value.job_id = id;
    value.connection = 7;
    value.gzip = true;
    value.cert_version = 3;
    value.shape = {128, 128};
    value.target[2] = 8;
    for (std::size_t i = 0; i < value.header.size(); ++i)
        value.header[i] = static_cast<std::uint8_t>(i + 3);
    return value;
}

void check_case(std::uint32_t width, std::uint32_t offset, std::uint32_t prefix) {
    TemporaryDirectory directory;
    const fs::path journal = directory.root / "ledger";
    const fs::path before_path = directory.root / "before";
    const fs::path after_path = directory.root / "after";
    MinerLedger ledger(journal, "tail218");

    const MinerPlan initial = ledger.claim(job(), true, false);
    require(initial.index == 0, "fresh series must start at zero");

    for (std::uint32_t packet = 0; packet <= offset; packet += width) {
        for (std::uint32_t i = 0; i < width; ++i)
            ledger.reserve_attempt(initial.series, packet + i, true);

        if (packet < offset) {
            for (std::uint32_t i = 0; i < width; ++i)
                ledger.finish(initial.series, packet + i, AttemptOutcome::miss);
        } else {
            for (std::uint32_t i = 0; i < prefix; ++i)
                ledger.finish(initial.series, packet + i, AttemptOutcome::miss);

            // Keep the original live: these copies are crash images of the
            // journal exactly before and after the cancellation write.
            fs::copy_file(journal, before_path, fs::copy_options::overwrite_existing);
            ledger.cancel_suffix(initial.series, packet + prefix, packet + width);
            fs::copy_file(journal, after_path, fs::copy_options::overwrite_existing);
        }
    }

    const auto end = offset + width;

    MinerLedger before_reader(before_path, "tail218");
    const MinerPlan before_next = before_reader.claim(job(), false, false);
    require(before_next.series != initial.series,
            "without the cancellation record the reserved series was reissued");
    require(before_next.index == 0, "replacement series must start at zero");

    MinerLedger after_reader(after_path, "tail218");
    const MinerPlan after_next = after_reader.claim(job(), false, false);
    if (end == 64) {
        require(after_next.series != initial.series,
                "the end of series 64 must start a new series");
        require(after_next.index == 0, "new series after 64 must start at zero");
    } else {
        require(after_next.series == initial.series,
                "cancelled packet must continue in the same series");
        require(after_next.index == end,
                "recovery must continue at the end of the cancelled packet");
    }
}

}  // namespace

int main() {
    try {
        for (std::uint32_t width = 16; width <= 32; width *= 2) {
            for (std::uint32_t offset = 0; offset < 64; offset += width) {
                for (std::uint32_t prefix = 1; prefix + 2 <= width; ++prefix)
                    check_case(width, offset, prefix);
            }
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
