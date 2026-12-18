// SPDX-License-Identifier: MIT
#include "neuro/fullk.hpp"
#include "neuro/miner_ledger.hpp"
#include "neuro/pearl_input.hpp"
#include "neuro/pearl_proof.hpp"
#include "fixtures/pearl_golden.hpp"
#include "cp_noise.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
namespace fs = std::filesystem;
namespace fullk = neuro::fullk;
namespace pearl = neuro::pearl;
namespace proof = neuro::proof;

constexpr fullk::Shape geometry{1536, 6016};
constexpr fullk::Shape baseline{1536, 5120};
static_assert(fullk::valid_panel(geometry) && fullk::compact_panel(geometry));

void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

struct TemporaryDirectory {
    fs::path root;
    TemporaryDirectory() {
        const auto stamp = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        root = fs::temp_directory_path() / ("neuro-gb202geo1-" + std::to_string(stamp));
        require(fs::create_directory(root), "cannot create temporary directory");
    }
    ~TemporaryDirectory() { std::error_code error; fs::remove_all(root, error); }
};

proof::Target easy_target() {
    proof::Target target{};
    // Exactly nBits 0x1e1fffff, below the 2^19 scaling overflow boundary.
    target[2] = 0x1f;
    target[3] = target[4] = 0xff;
    return target;
}

std::string hash_hex(const pearl::Digest& hash) {
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (auto it = hash.rbegin(); it != hash.rend(); ++it) out << std::setw(2) << unsigned(*it);
    return out.str();
}

std::string message_hex(const std::array<std::uint32_t, 16>& words) {
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (const auto word : words) out << std::setw(8) << word;
    return out.str();
}

pearl::Request request_v3() {
    const auto& fixture = neuro::pearl_golden::fixtures.back();
    pearl::Request request;
    request.shape = geometry;
    request.cert_version = 3;
    request.header.assign(fixture.header.begin(), fixture.header.end());
    request.seed.assign(pearl::attempt_seed_bytes, 0);
    request.attempt_index = pearl::max_attempts - 1;
    request.defer_a_noise = request.narrow_deferred = true;
    return request;
}

void check_v3_proof(bool export_fixture = false) {
    auto request = request_v3();
    auto narrow = pearl::prepare_zero_b(request);
    require(narrow.mutation_rows.size() == pearl::max_attempts &&
                std::any_of(narrow.mutation_rows.begin(), narrow.mutation_rows.end(),
                            [](int row) { return row >= 1024; }),
            "attempt replay did not reach the last 512 rows");
    std::vector<std::int8_t> zeros(std::size_t(geometry.cols) * fullk::inner, 0);
    pearl::Digest expected_root{};
    pearl_keyed_digest_int8(zeros.data(), zeros.size(), narrow.job_key.data(), expected_root.data());
    require(expected_root == narrow.commitment_b, "6016-column zero-B commitment differs from donor");

    auto dense = narrow;
    pearl::fuse_noisy_a(dense);
    const proof::Tile last{geometry.rows - fullk::hash_rows, geometry.cols - fullk::hash_cols};
    const auto panel = pearl::materialize_proof_panel(narrow, last.row, last.col);
    constexpr auto panel_bytes = std::size_t(16) * fullk::inner;
    const std::vector<std::int8_t> expected_a(dense.noisy.a.end() - panel_bytes, dense.noisy.a.end());
    const std::vector<std::int8_t> expected_bt(dense.noisy.bt.end() - panel_bytes, dense.noisy.bt.end());
    require(panel.a == expected_a && panel.bt == expected_bt,
            "last-tile extraction differs from the dense noisy matrices");

    const auto selected_tile = fullk::reference(panel);
    fullk::Result selected;
    const auto tiles = fullk::tile_count(geometry);
    selected.transcript.resize(fullk::transcript_words(geometry));
    for (int step = 1; step <= fullk::milestones; ++step)
        selected.transcript[std::size_t(step) * tiles - 1] = selected_tile.transcript[step * 2 - 1];
    const auto easy = easy_target();
    const auto jackpot = proof::evaluate_tile(dense, selected, last, easy);
    require(jackpot.meets_target, "last 6016-column tile misses the fixed easy target");

    const auto plain = proof::build_plain(request, dense, last);
    require(proof::build_deferred_plain(request, narrow, last) == plain,
            "deferred and dense proofs differ for the last tile");
    const auto witness = proof::make_witness(request, dense, last);
    require(proof::build_witness(request, last, witness) == plain,
            "witness and plain proof differ for the last tile");
    const auto accepted = proof::verify_plain(request.header, plain, easy, request.cert_version);
    require(accepted.valid, "donor FFI rejected the 6016-column proof: " + accepted.error);
    proof::Target zero{};
    const auto rejected = proof::verify_plain(request.header, plain, zero, request.cert_version);
    require(!rejected.valid && rejected.error.find("Jackpot hash 0x" + hash_hex(jackpot.hash)) != std::string::npos &&
                rejected.error.find("recomputed msg=" + message_hex(jackpot.message)) != std::string::npos,
            "donor FFI disagreed with the independently computed last-tile jackpot");

    const auto again = pearl::prepare_zero_b(request);
    require(again.signal_a.empty() && again.signal_stamp == narrow.signal_stamp &&
                again.commitment_a == narrow.commitment_a && again.commitment_b == narrow.commitment_b &&
                again.mutation_rows == narrow.mutation_rows,
            "same-attempt cache restoration changed the 6016-column input");
    if (export_fixture) {
        std::cout << std::hex << std::setfill('0');
        for (auto byte : request.header) std::cout << std::setw(2) << unsigned(byte);
        std::cout << '\n' << plain << '\n';
        return;
    }
    std::cout << "{\"stage\":\"v3_proof\",\"attempts\":" << narrow.mutation_rows.size()
              << ",\"last_tile_row\":" << last.row << ",\"last_tile_col\":" << last.col
              << ",\"proof_base64_bytes\":" << plain.size() << ",\"donor_ffi_accept\":true"
              << ",\"zero_target_rejected\":true}\n";
}

neuro::host::Job recovery_job() {
    auto request = request_v3();
    neuro::host::Job job;
    job.job_id = "gb202geo1";
    std::copy(request.header.begin(), request.header.end(), job.header.begin());
    job.target = easy_target();
    job.cert_version = 3;
    job.shape = geometry;
    job.connection = 1;
    return job;
}

void check_recovery(const fs::path& directory) {
    auto job = recovery_job();
    const auto path = directory / "geometry.ledger";
    neuro::host::MinerLedger ledger(path, "gb202geo1-test");
    require(ledger.next_connection() == job.connection, "unexpected ledger connection epoch");
    const auto first = ledger.claim(job);
    ledger.reserve_attempt(first.series, first.index);
    ledger.finish(first.series, first.index, neuro::host::AttemptOutcome::miss);
    const auto copy = directory / "geometry-reopened.ledger";
    require(fs::copy_file(path, copy), "cannot copy geometry journal");
    neuro::host::MinerLedger reopened(copy, "gb202geo1-test");
    const auto resumed = reopened.claim(job);
    require(resumed.series == first.series && resumed.index == 1 && resumed.seed == first.seed,
            "reopen changed the 6016-column consumed prefix");
    job.shape = baseline;
    const auto other = reopened.claim(job);
    require(other.series != first.series && other.index == 0,
            "6016 and 5120 share the same durable job identity");
    std::cout << "{\"stage\":\"recovery\",\"resumed_series\":" << resumed.series
              << ",\"resumed_index\":" << resumed.index << ",\"baseline_series\":" << other.series
              << ",\"baseline_index\":" << other.index << "}\n";
}

// Compare a digest of the synthetic series seed across processes without logging the seed.
std::string seed_tag(const neuro::host::Seed& seed) {
    pearl::Digest digest{}, key{};
    pearl_keyed_digest_int8(reinterpret_cast<const std::int8_t*>(seed.data()), seed.size(),
                           key.data(), digest.data());
    return hash_hex(digest);
}

void write_fresh_journal(const fs::path& path) {
    auto job = recovery_job();
    neuro::host::MinerLedger ledger(path, "gb202geo1-test");
    require(ledger.next_connection() == job.connection, "unexpected fresh ledger epoch");
    const auto first = ledger.claim(job);
    ledger.reserve_attempt(first.series, first.index);
    ledger.finish(first.series, first.index, neuro::host::AttemptOutcome::miss);
    std::cout << "{\"stage\":\"fresh_write\",\"series\":" << first.series
              << ",\"seed_tag\":\"" << seed_tag(first.seed) << "\""
              << ",\"next_index\":" << first.index + 1 << "}\n";
}

void resume_fresh_journal(const fs::path& path) {
    auto job = recovery_job();
    neuro::host::MinerLedger ledger(path, "gb202geo1-test");
    const auto resumed = ledger.claim(job);
    require(resumed.series == 1 && resumed.index == 1,
            "fresh process did not recover the 6016-column prefix");
    job.shape = baseline;
    const auto other = ledger.claim(job);
    require(other.series == 2 && other.index == 0,
            "fresh process confused 6016 and 5120 identities");
    std::cout << "{\"stage\":\"fresh_resume\",\"resumed_series\":" << resumed.series
              << ",\"seed_tag\":\"" << seed_tag(resumed.seed) << "\""
              << ",\"resumed_index\":" << resumed.index << ",\"baseline_series\":" << other.series
              << ",\"baseline_index\":" << other.index << "}\n";
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 2 && std::string(argv[1]) == "--export-v3") {
            check_v3_proof(true);
            return 0;
        }
        if (argc == 3 && std::string(argv[1]) == "--write-journal") {
            write_fresh_journal(argv[2]);
            return 0;
        }
        if (argc == 3 && std::string(argv[1]) == "--resume-journal") {
            resume_fresh_journal(argv[2]);
            return 0;
        }
        require(argc <= 2, "usage: neuro_gb202geo1_test [v3_proof|recovery]");
        const std::string stage = argc == 2 ? argv[1] : "";
        require(stage.empty() || stage == "v3_proof" || stage == "recovery", "unknown test stage");
        if (stage.empty() || stage == "v3_proof") check_v3_proof();
        if (stage.empty() || stage == "recovery") {
            TemporaryDirectory directory;
            check_recovery(directory.root);
        }
        std::cout << "{\"stage\":\"complete\",\"experimental_geometry\":\"1536x6016\"}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "gb202geo1_test: " << error.what() << '\n';
        return 1;
    }
}
