// SPDX-License-Identifier: MIT
#include "neuro/miner_ledger.hpp"
#include "blake3.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstring>
#include <fstream>
#include <limits>
#include <map>
#include <mutex>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace neuro::host {
namespace {
using Hash = std::array<std::uint8_t, 32>;
constexpr std::uint64_t max_bytes = 4ull * 1024ull * 1024ull;
constexpr std::size_t max_jobs = 1024;
constexpr std::size_t max_open = 1024;
// Every job kept here can add 64 attempt records to every hot write.
// Inactive prefixes live in the cold index and return on demand.
constexpr std::size_t hot_jobs = 8;
constexpr std::size_t max_unresolved = 64;
constexpr char magic[] = "NMLEDG01";
constexpr char domain[] = "neuro/miner-ledger/frame/v1";

[[noreturn]] void invalid(const std::string& message) {
    throw std::runtime_error("miner ledger: " + message);
}
void require(bool condition, const std::string& message) {
    if (!condition) invalid(message);
}

struct AttemptRec {
    bool reserved = false;
    AttemptOutcome outcome = AttemptOutcome::running;
    bool intent = false;
    bool uncertain = false;
    bool responded = false;
    bool accepted = false;
    bool grouped = false;  // Live reservation policy only. Never serialized.
    std::uint64_t connection = 0;
    int request_id = 0;
};
struct Series {
    std::uint64_t id = 0;
    std::uint64_t job_series = 0;
    Hash fingerprint{};
    std::string job_id;
    Seed seed{};
    std::array<AttemptRec, pearl::max_attempts> attempts{};
};
struct JobProgress {
    Hash fingerprint{};
    std::uint64_t next_series = 0;
};
// Copy-on-write index pages. The main checkpoint alone selects the committed
// slot and digest of each page. An interrupted replacement leaves the old slot
// readable. Job state is partitioned by the first byte of its fingerprint.
struct PageRef {
    std::uint8_t slot = 0;
    Hash digest{};
};
struct State {
    std::string scope;
    Seed root{};
    std::uint64_t connection = 0;
    std::uint64_t next_id = 1;
    std::vector<JobProgress> jobs;
    std::vector<Series> open;
    std::map<std::uint8_t, PageRef> pages;
    FoldedAttempts folded;
};

void put_u8(std::vector<std::uint8_t>& out, std::uint8_t value) { out.push_back(value); }
void put_u32(std::vector<std::uint8_t>& out, std::uint32_t value) {
    for (int i = 0; i < 4; ++i) out.push_back(static_cast<std::uint8_t>(value >> (8 * i)));
}
void put_u64(std::vector<std::uint8_t>& out, std::uint64_t value) {
    for (int i = 0; i < 8; ++i) out.push_back(static_cast<std::uint8_t>(value >> (8 * i)));
}
void put_bytes(std::vector<std::uint8_t>& out, const void* data, std::size_t size) {
    const auto* bytes = static_cast<const std::uint8_t*>(data);
    out.insert(out.end(), bytes, bytes + size);
}

struct Reader {
    const std::uint8_t* data;
    std::size_t size;
    std::size_t at = 0;
    std::uint8_t u8() {
        require(at < size, "truncated record");
        return data[at++];
    }
    std::uint32_t u32() {
        std::uint32_t value = 0;
        for (int i = 0; i < 4; ++i) value |= static_cast<std::uint32_t>(u8()) << (8 * i);
        return value;
    }
    std::uint64_t u64() {
        std::uint64_t value = 0;
        for (int i = 0; i < 8; ++i) value |= static_cast<std::uint64_t>(u8()) << (8 * i);
        return value;
    }
    void bytes(void* dest, std::size_t count) {
        require(count <= size - at, "truncated record");
        std::memcpy(dest, data + at, count);
        at += count;
    }
    std::string str() {
        const auto length = u32();
        require(length <= 255 && length <= size - at, "invalid string");
        std::string value(reinterpret_cast<const char*>(data + at), length);
        at += length;
        return value;
    }
};

Hash mix(const std::uint8_t* body, std::size_t size) {
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    blake3_hasher_update(&hasher, domain, sizeof(domain) - 1);
    blake3_hasher_update(&hasher, body, size);
    Hash out{};
    blake3_hasher_finalize(&hasher, out.data(), out.size());
    return out;
}

Hash fingerprint(const Job& job) {
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    const char label[] = "neuro/miner/job/v1";
    blake3_hasher_update(&hasher, label, sizeof(label) - 1);
    blake3_hasher_update(&hasher, job.job_id.data(), job.job_id.size());
    blake3_hasher_update(&hasher, job.header.data(), job.header.size());
    blake3_hasher_update(&hasher, job.target.data(), job.target.size());
    const std::uint32_t cert = static_cast<std::uint32_t>(job.cert_version);
    const std::uint32_t rows = static_cast<std::uint32_t>(job.shape.rows);
    const std::uint32_t cols = static_cast<std::uint32_t>(job.shape.cols);
    blake3_hasher_update(&hasher, &cert, sizeof(cert));
    blake3_hasher_update(&hasher, &rows, sizeof(rows));
    blake3_hasher_update(&hasher, &cols, sizeof(cols));
    Hash out{};
    blake3_hasher_finalize(&hasher, out.data(), out.size());
    return out;
}

Seed derive_seed(const Seed& root, const Hash& fp, std::uint64_t series) {
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    const char label[] = "neuro/miner/series/v1";
    blake3_hasher_update(&hasher, label, sizeof(label) - 1);
    blake3_hasher_update(&hasher, root.data(), root.size());
    blake3_hasher_update(&hasher, fp.data(), fp.size());
    std::uint8_t number[8];
    for (int i = 0; i < 8; ++i) number[i] = static_cast<std::uint8_t>(series >> (8 * i));
    blake3_hasher_update(&hasher, number, sizeof(number));
    Seed out{};
    blake3_hasher_finalize(&hasher, out.data(), out.size());
    return out;
}

void validate_job(const Job& job) {
    require(!job.job_id.empty() && job.job_id.size() <= 127 &&
                job.job_id.find('\0') == std::string::npos,
            "invalid job id");
    require(job.cert_version == 2 || job.cert_version == 3, "invalid certificate version");
    require(fullk::valid_panel(job.shape), "invalid job dimensions");
    (void)proof::scaled_target(job.target);
}

bool known_outcome(std::uint8_t value) {
    return value >= static_cast<std::uint8_t>(AttemptOutcome::running) &&
           value <= static_cast<std::uint8_t>(AttemptOutcome::discarded);
}

bool terminal(const AttemptRec& attempt) {
    if (!attempt.reserved || attempt.uncertain || (attempt.intent && !attempt.responded)) return false;
    return attempt.outcome == AttemptOutcome::miss || attempt.outcome == AttemptOutcome::cancelled ||
           attempt.outcome == AttemptOutcome::error || attempt.outcome == AttemptOutcome::interrupted ||
           attempt.outcome == AttemptOutcome::discarded || attempt.outcome == AttemptOutcome::accepted ||
           attempt.outcome == AttemptOutcome::rejected || attempt.outcome == AttemptOutcome::uncertain;
}

bool series_settled(const Series& series) {
    for (const auto& attempt : series.attempts)
        if (!terminal(attempt)) return false;
    return true;
}

std::size_t unresolved_count(const State& state) {
    std::size_t count = 0;
    for (const auto& series : state.open)
        for (const auto& attempt : series.attempts)
            if (attempt.uncertain || (attempt.intent && !attempt.responded)) ++count;
    return count;
}

std::uint32_t first_unreserved(const Series& series) {
    for (std::uint32_t i = 0; i < series.attempts.size(); ++i)
        if (!series.attempts[i].reserved) return i;
    return static_cast<std::uint32_t>(series.attempts.size());
}

std::uint64_t folded_count(const FoldedAttempts& totals) {
    std::uint64_t sum = 0;
    for (const auto count : {totals.misses, totals.accepted, totals.cancelled,
                             totals.rejected, totals.discarded, totals.interrupted, totals.errors}) {
        if (count > std::numeric_limits<std::uint64_t>::max() - sum) invalid("folded count overflow");
        sum += count;
    }
    return sum;
}

void drop_settled(State& state) {
    // Retire each real series exactly once, under the existing writer lock.
    // A window can reserve future IDs without computing any of their slots.
    auto& totals = state.folded;
    auto& open = state.open;
    open.erase(std::remove_if(open.begin(), open.end(), [&](const Series& series) {
        if (!series_settled(series)) return false;
        if (folded_count(totals) > std::numeric_limits<std::uint64_t>::max() - series.attempts.size())
            invalid("folded count overflow");
        for (const auto& attempt : series.attempts) {
            switch (attempt.outcome) {
                case AttemptOutcome::miss: ++totals.misses; break;
                case AttemptOutcome::accepted: ++totals.accepted; break;
                case AttemptOutcome::cancelled: ++totals.cancelled; break;
                case AttemptOutcome::rejected: ++totals.rejected; break;
                case AttemptOutcome::discarded: ++totals.discarded; break;
                case AttemptOutcome::interrupted: ++totals.interrupted; break;
                case AttemptOutcome::error: ++totals.errors; break;
                default: invalid("unresolved outcome in retired series");
            }
        }
        return true;
    }), open.end());
}

bool recover(State& state) {
    bool changed = false;
    for (auto& series : state.open) {
        for (auto& attempt : series.attempts) {
            if (!attempt.reserved) continue;
            if (attempt.outcome == AttemptOutcome::running) {
                attempt.outcome = AttemptOutcome::interrupted;
                changed = true;
            } else if (attempt.outcome == AttemptOutcome::found && !attempt.intent && !attempt.responded) {
                attempt.outcome = AttemptOutcome::discarded;
                changed = true;
            } else if ((attempt.outcome == AttemptOutcome::intent || attempt.intent) && !attempt.responded &&
                       !attempt.uncertain) {
                attempt.intent = true;
                attempt.uncertain = true;
                attempt.outcome = AttemptOutcome::uncertain;
                changed = true;
            }
        }
    }
    const auto before = state.open.size();
    drop_settled(state);
    return changed || state.open.size() != before;
}

JobProgress& progress_for(State& state, const Hash& fp) {
    for (auto& job : state.jobs)
        if (job.fingerprint == fp) return job;
    require(state.jobs.size() < max_jobs, "job counter capacity exceeded");
    state.jobs.push_back(JobProgress{fp, 0});
    return state.jobs.back();
}

Series* find_series(State& state, std::uint64_t id) {
    for (auto& series : state.open)
        if (series.id == id) return &series;
    return nullptr;
}
Series& series_at(State& state, std::uint64_t id) {
    auto* series = find_series(state, id);
    require(series, "unknown series");
    return *series;
}
AttemptRec& attempt_at(Series& series, std::uint32_t index) {
    require(index < series.attempts.size(), "attempt index exceeds 63");
    return series.attempts[index];
}

std::vector<std::uint8_t> header_body(const State& state, bool page = false) {
    std::vector<std::uint8_t> body;
    // Only the main checkpoint owns the totals. Cold pages may be superseded
    // by hot state and must never carry another copy for accounting.
    const bool counted = !page && folded_count(state.folded) != 0;
    put_u8(body, page ? 3 : counted ? 4 : state.pages.empty() ? 1 : 2);
    put_u32(body, static_cast<std::uint32_t>(state.scope.size()));
    put_bytes(body, state.scope.data(), state.scope.size());
    put_bytes(body, state.root.data(), state.root.size());
    put_u64(body, state.connection);
    put_u64(body, state.next_id);
    put_u32(body, static_cast<std::uint32_t>(state.jobs.size()));
    for (const auto& job : state.jobs) {
        put_bytes(body, job.fingerprint.data(), job.fingerprint.size());
        put_u64(body, job.next_series);
    }
    put_u32(body, static_cast<std::uint32_t>(state.open.size()));
    for (const auto& series : state.open) {
        put_u64(body, series.id);
        put_u64(body, series.job_series);
        put_bytes(body, series.fingerprint.data(), series.fingerprint.size());
        put_u32(body, static_cast<std::uint32_t>(series.job_id.size()));
        put_bytes(body, series.job_id.data(), series.job_id.size());
        put_bytes(body, series.seed.data(), series.seed.size());
        const auto count = page ? first_unreserved(series) : series.attempts.size();
        if (page) put_u8(body, static_cast<std::uint8_t>(count));
        for (std::size_t i = 0; i < count; ++i) {
            const auto& attempt = series.attempts[i];
            put_u8(body, attempt.reserved ? 1 : 0);
            put_u8(body, static_cast<std::uint8_t>(attempt.outcome));
            put_u8(body, attempt.intent ? 1 : 0);
            put_u8(body, attempt.uncertain ? 1 : 0);
            put_u8(body, attempt.responded ? 1 : 0);
            put_u8(body, attempt.accepted ? 1 : 0);
            put_u64(body, attempt.connection);
            put_u32(body, static_cast<std::uint32_t>(attempt.request_id));
        }
    }
    if (counted || !state.pages.empty()) {
        put_u32(body, static_cast<std::uint32_t>(state.pages.size()));
        for (const auto& [key, ref] : state.pages) {
            put_u8(body, key);
            put_u8(body, ref.slot);
            put_bytes(body, ref.digest.data(), ref.digest.size());
        }
    }
    if (counted) {
        put_u64(body, state.folded.misses);
        put_u64(body, state.folded.accepted);
        put_u64(body, state.folded.cancelled);
        put_u64(body, state.folded.rejected);
        put_u64(body, state.folded.discarded);
        put_u64(body, state.folded.interrupted);
        put_u64(body, state.folded.errors);
    }
    return body;
}

void apply_header(State& state, Reader& input, bool page = false) {
    const auto tag = input.u8();
    require(page ? tag == 3 : tag == 1 || tag == 2 || tag == 4, "checkpoint header required");
    require(state.scope.empty(), "duplicate header");
    state.scope = input.str();
    require(!state.scope.empty() && state.scope.size() <= 255, "invalid peer scope");
    input.bytes(state.root.data(), state.root.size());
    bool any = false;
    for (auto byte : state.root) any = any || byte != 0;
    require(any, "missing ledger root");
    state.connection = input.u64();
    state.next_id = input.u64();
    require(state.next_id > 0, "invalid series counter");
    const auto jobs = input.u32();
    require(jobs <= (page ? max_bytes / 40 : max_jobs), "job counter capacity exceeded");
    for (std::uint32_t i = 0; i < jobs; ++i) {
        JobProgress job;
        input.bytes(job.fingerprint.data(), job.fingerprint.size());
        job.next_series = input.u64();
        state.jobs.push_back(job);
    }
    const auto open_count = input.u32();
    require(open_count <= (page ? jobs : max_open), "too many open series");
    for (std::uint32_t i = 0; i < open_count; ++i) {
        Series series;
        series.id = input.u64();
        series.job_series = input.u64();
        require(series.id > 0 && series.id < state.next_id, "series id is outside the checkpoint");
        input.bytes(series.fingerprint.data(), series.fingerprint.size());
        series.job_id = input.str();
        require(!series.job_id.empty() && series.job_id.size() <= 127, "invalid stored job id");
        input.bytes(series.seed.data(), series.seed.size());
        const auto count = page ? input.u8() : series.attempts.size();
        require(count <= series.attempts.size(), "invalid attempt count");
        for (std::size_t i = 0; i < count; ++i) {
            auto& attempt = series.attempts[i];
            const auto reserved = input.u8();
            const auto outcome = input.u8();
            const auto intent = input.u8();
            const auto uncertain = input.u8();
            const auto responded = input.u8();
            const auto accepted = input.u8();
            require(reserved <= 1 && intent <= 1 && uncertain <= 1 && responded <= 1 && accepted <= 1,
                    "invalid attempt flags");
            require(known_outcome(outcome), "invalid attempt outcome");
            attempt.reserved = reserved != 0;
            attempt.outcome = static_cast<AttemptOutcome>(outcome);
            attempt.intent = intent != 0;
            attempt.uncertain = uncertain != 0;
            attempt.responded = responded != 0;
            attempt.accepted = accepted != 0;
            attempt.connection = input.u64();
            const auto request = input.u32();
            require(request <= 0x7fffffffu, "invalid request id");
            attempt.request_id = static_cast<int>(request);
            if (page) require(terminal(attempt), "unfinished attempt in cold index");
        }
        state.open.push_back(std::move(series));
    }
    if (tag == 2 || tag == 4) {
        const auto pages = input.u32();
        require((tag == 4 || pages) && pages <= 256, "invalid cold index");
        for (std::uint32_t i = 0; i < pages; ++i) {
            const auto key = input.u8();
            PageRef ref;
            ref.slot = input.u8();
            input.bytes(ref.digest.data(), ref.digest.size());
            require(ref.slot <= 1 && state.pages.emplace(key, ref).second, "invalid cold page");
        }
    }
    if (tag == 4) {
        state.folded = {input.u64(), input.u64(), input.u64(), input.u64(),
                        input.u64(), input.u64(), input.u64()};
        const auto count = folded_count(state.folded);
        require(count && count % pearl::max_attempts == 0 &&
                    count / pearl::max_attempts + state.open.size() < state.next_id,
                "invalid folded series count");
    }
    require(input.at == input.size, "header suffix");
}

Seed make_root(const std::string& scope) {
    Seed entropy{};
    std::random_device device;
    for (std::size_t i = 0; i < entropy.size();) {
        const auto value = device();
        for (int byte = 0; byte < 4 && i < entropy.size(); ++byte, ++i)
            entropy[i] = static_cast<std::uint8_t>(value >> (8 * byte));
    }
#ifndef _WIN32
    std::ifstream urandom("/dev/urandom", std::ios::binary);
    if (urandom) {
        Seed extra{};
        urandom.read(reinterpret_cast<char*>(extra.data()), static_cast<std::streamsize>(extra.size()));
        if (urandom.gcount() == static_cast<std::streamsize>(extra.size())) {
            for (std::size_t i = 0; i < entropy.size(); ++i) entropy[i] ^= extra[i];
        }
    }
#endif
    blake3_hasher hasher;
    blake3_hasher_init(&hasher);
    const char label[] = "neuro/miner/root/v1";
    blake3_hasher_update(&hasher, label, sizeof(label) - 1);
    blake3_hasher_update(&hasher, entropy.data(), entropy.size());
    blake3_hasher_update(&hasher, scope.data(), scope.size());
    Seed root{};
    blake3_hasher_finalize(&hasher, root.data(), root.size());
    return root;
}

std::string json_escape(const std::string& text) {
    std::string out;
    for (unsigned char c : text) {
        if (c == '"' || c == '\\') {
            out.push_back('\\');
            out.push_back(static_cast<char>(c));
        } else if (c < 0x20) {
            out += "\\u00";
            constexpr char hex[] = "0123456789abcdef";
            out.push_back(hex[c >> 4]);
            out.push_back(hex[c & 15]);
        } else {
            out.push_back(static_cast<char>(c));
        }
    }
    return out;
}

#ifdef _WIN32
struct OwnedHandle {
    HANDLE handle = INVALID_HANDLE_VALUE;
    ~OwnedHandle() { if (handle != INVALID_HANDLE_VALUE) CloseHandle(handle); }
    OwnedHandle() = default;
    explicit OwnedHandle(HANDLE value) : handle(value) {}
    OwnedHandle(const OwnedHandle&) = delete;
    OwnedHandle& operator=(const OwnedHandle&) = delete;
    OwnedHandle(OwnedHandle&& other) noexcept : handle(other.handle) { other.handle = INVALID_HANDLE_VALUE; }
    OwnedHandle& operator=(OwnedHandle&& other) noexcept {
        if (this != &other) {
            if (handle != INVALID_HANDLE_VALUE) CloseHandle(handle);
            handle = other.handle;
            other.handle = INVALID_HANDLE_VALUE;
        }
        return *this;
    }
};
OwnedHandle open_handle(const std::filesystem::path& path, bool create) {
    return OwnedHandle(CreateFileW(path.c_str(), GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ, nullptr,
                                   create ? OPEN_ALWAYS : OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr));
}
void lock_exclusive(HANDLE file) {
    OVERLAPPED over{};
    require(LockFileEx(file, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &over) != 0,
            "ledger is already open");
}
void write_new_file(const std::filesystem::path& path, const std::uint8_t* data, std::size_t size) {
    auto out = open_handle(path, true);
    require(out.handle != INVALID_HANDLE_VALUE, "cannot write checkpoint");
    LARGE_INTEGER zero{};
    require(SetFilePointerEx(out.handle, zero, nullptr, FILE_BEGIN) != 0, "rewind failed");
    require(SetEndOfFile(out.handle) != 0, "truncate failed");
    while (size) {
        DWORD wrote = 0;
        require(WriteFile(out.handle, data, static_cast<DWORD>(size), &wrote, nullptr) != 0 && wrote > 0,
                "short write");
        data += wrote;
        size -= wrote;
    }
    require(FlushFileBuffers(out.handle) != 0, "flush failed");
}
void replace_file(const std::filesystem::path& temp, const std::filesystem::path& path) {
    require(MoveFileExW(temp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0,
            "cannot replace ledger");
}
std::vector<std::uint8_t> read_file(const std::filesystem::path& path) {
    auto in = open_handle(path, false);
    require(in.handle != INVALID_HANDLE_VALUE, "cannot read ledger");
    LARGE_INTEGER size{};
    require(GetFileSizeEx(in.handle, &size) != 0 && size.QuadPart >= 0 &&
                static_cast<std::uint64_t>(size.QuadPart) <= max_bytes, "invalid ledger size");
    std::vector<std::uint8_t> data(static_cast<std::size_t>(size.QuadPart));
    std::size_t at = 0;
    while (at < data.size()) {
        DWORD got = 0;
        require(ReadFile(in.handle, data.data() + at, static_cast<DWORD>(data.size() - at), &got, nullptr) != 0 &&
                    got > 0,
                "short read");
        at += got;
    }
    return data;
}
#else
struct OwnedFd {
    int fd = -1;
    ~OwnedFd() { if (fd >= 0) ::close(fd); }
    explicit OwnedFd(int value) : fd(value) {}
    OwnedFd(const OwnedFd&) = delete;
    OwnedFd& operator=(const OwnedFd&) = delete;
    OwnedFd(OwnedFd&& other) noexcept : fd(other.fd) { other.fd = -1; }
    OwnedFd& operator=(OwnedFd&& other) noexcept {
        if (this != &other) {
            if (fd >= 0) ::close(fd);
            fd = other.fd;
            other.fd = -1;
        }
        return *this;
    }
};
OwnedFd open_fd(const std::filesystem::path& path, bool create) {
    return OwnedFd(::open(path.c_str(), O_RDWR | O_CLOEXEC | (create ? O_CREAT : 0), 0600));
}
void lock_exclusive(int fd) {
    for (;;) {
        if (flock(fd, LOCK_EX | LOCK_NB) == 0) return;
        if (errno == EINTR) continue;
        invalid(std::string("ledger is already open (") + std::strerror(errno) + ")");
    }
}
void write_new_file(const std::filesystem::path& path, const std::uint8_t* data, std::size_t size) {
    auto out = open_fd(path, true);
    require(out.fd >= 0, "cannot write checkpoint");
    require(ftruncate(out.fd, 0) == 0, "truncate failed");
    require(lseek(out.fd, 0, SEEK_SET) == 0, "rewind failed");
    while (size) {
        const auto wrote = ::write(out.fd, data, size);
        require(wrote > 0, "short write");
        data += wrote;
        size -= static_cast<std::size_t>(wrote);
    }
    require(fsync(out.fd) == 0, "flush failed");
}
void replace_file(const std::filesystem::path& temp, const std::filesystem::path& path) {
    require(rename(temp.c_str(), path.c_str()) == 0, "cannot replace ledger");
    auto parent = path.parent_path();
    if (parent.empty()) parent = ".";
    OwnedFd dir(::open(parent.c_str(), O_RDONLY | O_CLOEXEC));
    require(dir.fd >= 0 && ::fsync(dir.fd) == 0, "directory flush failed");
}
std::vector<std::uint8_t> read_file(const std::filesystem::path& path) {
    auto in = open_fd(path, false);
    require(in.fd >= 0, "cannot read ledger");
    struct stat st {};
    require(fstat(in.fd, &st) == 0 && st.st_size >= 0 &&
                static_cast<std::uint64_t>(st.st_size) <= max_bytes, "invalid ledger size");
    std::vector<std::uint8_t> data(static_cast<std::size_t>(st.st_size));
    std::size_t at = 0;
    while (at < data.size()) {
        const auto got = ::read(in.fd, data.data() + at, data.size() - at);
        require(got > 0, "short read");
        at += static_cast<std::size_t>(got);
    }
    return data;
}
#endif

} // namespace

struct MinerLedger::Impl {
    std::filesystem::path path;
#ifdef _WIN32
    OwnedHandle lock;
#else
    OwnedFd lock;
#endif
    State state;
    std::set<int> archived_requests;
    // Only the most recently published image can cover future attempts.
    // Zero is not a series id. These fields never go into the journal.
    std::uint64_t covered_series = 0;
    std::uint32_t covered_from = 0;
    bool pending_misses = false;
    struct SeriesWindow {
        Hash fingerprint{};
        std::uint64_t next_id = 0;
        std::uint64_t next_series = 0;
        std::uint64_t remaining = 0;
        bool previous_missed = false;
    } window;
    std::uint64_t frames = 0;
    std::uint64_t bytes = 0;
    bool poisoned = false;
    std::mutex mutex;

    explicit Impl(const std::filesystem::path& journal, std::string scope)
#ifdef _WIN32
        : path(journal), lock(INVALID_HANDLE_VALUE) {
#else
        : path(journal), lock(-1) {
#endif
        require(!journal.empty(), "empty ledger path");
        auto parent = journal.parent_path();
        if (parent.empty()) parent = ".";
        require(std::filesystem::is_directory(parent), "parent directory must already exist");
        require(!scope.empty() && scope.size() <= 255, "invalid peer scope");
        const auto lock_path = std::filesystem::path(journal.string() + ".lock");
#ifdef _WIN32
        lock = open_handle(lock_path, true);
        require(lock.handle != INVALID_HANDLE_VALUE, "cannot open ledger");
        lock_exclusive(lock.handle);
#else
        lock = open_fd(lock_path, true);
        require(lock.fd >= 0, "cannot open ledger");
        lock_exclusive(lock.fd);
#endif
        std::error_code error;
        if (!std::filesystem::exists(journal)) {
            require(!std::filesystem::exists(index_dir()), "missing checkpoint for cold index");
            state.scope = std::move(scope);
            state.root = make_root(state.scope);
            rewrite();
            return;
        }
        require(std::filesystem::is_regular_file(journal), "invalid ledger path");
        const auto size = std::filesystem::file_size(journal, error);
        require(!error && size > 0, "empty ledger");
        load(size);
        require(scope == state.scope, "peer scope differs");
        for (const auto& entry : state.pages) {
            const auto page = read_page(entry.first);
            for (const auto& series : page.open) remember_requests(series);
        }
        if (recover(state)) rewrite();
    }

    void load(std::uintmax_t size) {
        auto data = read_file(path);
        require(data.size() == size, "ledger changed while loading");
        require(data.size() >= 8 && std::memcmp(data.data(), magic, 8) == 0, "unsupported ledger");
        std::size_t at = 8;
        require(data.size() - at >= 4, "torn record length");
        std::uint32_t length = 0;
        for (int i = 0; i < 4; ++i) length |= static_cast<std::uint32_t>(data[at + i]) << (8 * i);
        at += 4;
        require(length >= 1 && length <= max_bytes - 44 && data.size() >= at + length + 32, "torn record");
        require(data.size() == at + length + 32, "event after a checkpoint header is not used");
        const auto* body = data.data() + at;
        Hash expect{};
        std::memcpy(expect.data(), body + length, expect.size());
        require(mix(body, length) == expect, "ledger hash mismatch");
        Reader input{body, length};
        apply_header(state, input);
        frames = 1;
        bytes = data.size();
    }

    std::filesystem::path index_dir() const {
        auto dir = path;
        dir += ".cold";
        return dir;
    }

    std::filesystem::path page_path(std::uint8_t key, std::uint8_t slot) const {
        return index_dir() / (std::to_string(key) + "." + std::to_string(slot));
    }

    State read_page(std::uint8_t key) const {
        State page;
        const auto it = state.pages.find(key);
        if (it == state.pages.end()) return page;
        const auto& ref = it->second;
        const auto data = read_file(page_path(key, ref.slot));
        require(!data.empty() && mix(data.data(), data.size()) == ref.digest, "cold index hash mismatch");
        Reader input{data.data(), data.size()};
        apply_header(page, input, true);
        require(page.scope == state.scope && page.root == state.root &&
                    page.next_id <= state.next_id && page.connection <= state.connection,
                "foreign cold index");
        return page;
    }

    void remember_requests(const Series& series) {
        for (const auto& a : series.attempts)
            if (a.intent && a.connection == state.connection) archived_requests.insert(a.request_id);
    }

    // Cooling a fingerprint must never hide an active handoff, a running
    // attempt or an uncertain send. Empty claims and terminal prefixes are safe.
    bool can_park(const Hash& fp) const {
        for (const auto& s : state.open) {
            if (s.fingerprint != fp) continue;
            const auto prefix = first_unreserved(s);
            for (std::size_t i = 0; i < s.attempts.size(); ++i)
                if (i < prefix ? !terminal(s.attempts[i]) : s.attempts[i].reserved) return false;
        }
        return true;
    }

    // Keep an older copy on promotion. A hot record always supersedes the
    // corresponding archived one until its next eviction replaces that copy.
    void park_one(const Hash& wanted) {
        if (state.jobs.size() < hot_jobs && state.open.size() < max_open) return;
        const auto it = std::find_if(state.jobs.begin(), state.jobs.end(), [&](const JobProgress& job) {
            return job.fingerprint != wanted && can_park(job.fingerprint);
        });
        if (it == state.jobs.end()) return;
        const auto fp = it->fingerprint;
        const auto key = fp[0];
        auto page = read_page(key);
        page.scope = state.scope;
        page.root = state.root;
        page.next_id = state.next_id;
        page.connection = state.connection;
        auto old = std::find_if(page.jobs.begin(), page.jobs.end(),
                                [&](const JobProgress& j) { return j.fingerprint == fp; });
        if (old == page.jobs.end()) page.jobs.push_back(*it);
        else *old = *it;
        const auto same = [&](const Series& s) { return s.fingerprint == fp; };
        page.open.erase(std::remove_if(page.open.begin(), page.open.end(), same), page.open.end());
        for (const auto& s : state.open) {
            if (!same(s)) continue;
            page.open.push_back(s);
            remember_requests(s);
        }
        const auto data = header_body(page, true);
        require(data.size() <= max_bytes, "cold page exceeds 4 MiB");
        std::filesystem::create_directory(index_dir());
        auto& ref = state.pages[key];
        const auto slot = static_cast<std::uint8_t>(1 - ref.slot);
        const auto target = page_path(key, slot);
        auto temp = target;
        temp += ".next";
        write_new_file(temp, data.data(), data.size());
        replace_file(temp, target);
        ref = {slot, mix(data.data(), data.size())};
        state.jobs.erase(it);
        state.open.erase(std::remove_if(state.open.begin(), state.open.end(), same), state.open.end());
    }

    void rewrite(std::uint64_t group = 0, std::uint32_t from = 0, bool precover_window = false) {
        if (poisoned) invalid("ledger is poisoned");
        covered_series = 0;
        window = {};
        SeriesWindow published;
        drop_settled(state);
        std::vector<std::uint8_t> body;
        if (group) {
            // Write-ahead reservation only in the snapshot. Recovery already
            // treats running attempts as consumed, including the unused tail.
            auto snapshot = state;
            auto& series = series_at(snapshot, group);
            for (auto& attempt : series.attempts) {
                if (!attempt.reserved) {
                    attempt.reserved = true;
                    attempt.outcome = AttemptOutcome::running;
                }
            }
            if (precover_window) {
                // Recovery retires the running group and continues from these
                // higher counters. Never materialize future seeds or attempts.
                auto& progress = progress_for(snapshot, series.fingerprint);
                constexpr auto limit = std::numeric_limits<std::uint64_t>::max();
                const auto extra = std::min<std::uint64_t>(
                    {7, limit - snapshot.next_id, limit - progress.next_series});
                published = {series.fingerprint, snapshot.next_id, progress.next_series, extra, false};
                snapshot.next_id += extra;
                progress.next_series += extra;
            }
            body = header_body(snapshot);
        } else {
            body = header_body(state);
        }
        const Hash hash = mix(body.data(), body.size());
        std::vector<std::uint8_t> record(8 + 4 + body.size() + 32);
        std::memcpy(record.data(), magic, 8);
        for (int i = 0; i < 4; ++i) record[8 + i] = static_cast<std::uint8_t>(body.size() >> (8 * i));
        std::memcpy(record.data() + 12, body.data(), body.size());
        std::memcpy(record.data() + 12 + body.size(), hash.data(), hash.size());
        require(record.size() <= max_bytes, "checkpoint exceeds 4 MiB");
        const auto temp = std::filesystem::path(path.string() + ".next");
        try {
            write_new_file(temp, record.data(), record.size());
            replace_file(temp, path);
        } catch (...) {
            poisoned = true;
            throw;
        }
        frames = 1;
        bytes = record.size();
        covered_series = group;
        pending_misses = false;
        covered_from = from;
        window = published;
    }

    void durable() { rewrite(); }
};

MinerLedger::MinerLedger(const std::filesystem::path& path, std::string peer_scope)
    : impl_(std::make_unique<Impl>(path, std::move(peer_scope))) {}
MinerLedger::~MinerLedger() = default;

std::uint64_t MinerLedger::next_connection() {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    require(impl_->state.connection != std::numeric_limits<std::uint64_t>::max(), "connection epochs exhausted");
    ++impl_->state.connection;
    impl_->archived_requests.clear();
    impl_->durable();
    return impl_->state.connection;
}
std::uint64_t MinerLedger::connection() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->state.connection;
}

MinerPlan MinerLedger::claim(const Job& job, bool precover_new, bool precover_window) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    require(!impl_->poisoned, "ledger is poisoned");
    validate_job(job);
    const auto fp = fingerprint(job);
    const bool grouped_window = precover_new && precover_window;
    auto& window = impl_->window;
    if (!grouped_window || window.fingerprint != fp) window = {};
    for (auto& series : impl_->state.open) {
        if (series.fingerprint != fp) continue;
        const auto index = first_unreserved(series);
        if (index < series.attempts.size()) return {series.id, series.seed, index};
    }
    auto& state = impl_->state;
    const bool hot = std::any_of(state.jobs.begin(), state.jobs.end(),
                                 [&](const JobProgress& j) { return j.fingerprint == fp; });
    State page;
    if (!hot) {
        try { page = impl_->read_page(fp[0]); }
        catch (...) { impl_->poisoned = true; throw; }
    }
    const auto parked = std::find_if(page.open.begin(), page.open.end(),
                                    [&](const Series& s) { return s.fingerprint == fp; });
    if (parked == page.open.end()) {
        require(unresolved_count(state) < max_unresolved, "unresolved share cap");
        require(state.next_id != std::numeric_limits<std::uint64_t>::max(), "series ids exhausted");
    }
    try {
        if (!hot || state.open.size() == max_open) {
            window = {};  // A promotion or staged page always requires publication.
            impl_->park_one(fp);
            require(state.open.size() < max_open, "too many open series");
            if (!hot) {
                require(state.jobs.size() < max_jobs, "job counter capacity exceeded");
                for (const auto& j : page.jobs)
                    if (j.fingerprint == fp) state.jobs.push_back(j);
                if (parked != page.open.end()) {
                    state.open.push_back(*parked);
                    impl_->durable();
                    return {parked->id, parked->seed, first_unreserved(*parked)};
                }
            }
        }
        auto& progress = progress_for(state, fp);
        require(progress.next_series < state.next_id, "invalid series counter");
        Series series;
        series.id = state.next_id++;
        series.job_series = progress.next_series++;
        series.fingerprint = fp;
        series.job_id = job.job_id;
        series.seed = derive_seed(state.root, fp, series.job_series);
        const auto plan = MinerPlan{series.id, series.seed, 0};
        state.open.push_back(std::move(series));
        // A window can roll over only after its preceding all-miss series
        // has left the hot set. Every other outcome rewrites the checkpoint.
        if (window.remaining && window.previous_missed && window.next_id == plan.series &&
            window.next_series == state.open.back().job_series) {
            --window.remaining;
            window.next_id = state.next_id;
            window.next_series = progress.next_series;
            window.previous_missed = false;
            impl_->covered_series = plan.series;
            impl_->covered_from = 0;
            return plan;
        }
        // Only a new series is guaranteed to have a free suffix from zero.
        // On interruption before reserve_attempt the unused group may be
        // skipped. The normal disconnect path writes the exact prefix.
        impl_->rewrite(precover_new ? plan.series : 0, 0, grouped_window);
        return plan;
    } catch (...) {
        // A staged page may already exist. Never flip a second time without
        // reopening the last committed checkpoint and its selected slots.
        impl_->poisoned = true;
        throw;
    }
}

void MinerLedger::reserve_attempt(std::uint64_t series_id, std::uint32_t index, bool reserve_group) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    require(!impl_->poisoned, "ledger is poisoned");
    auto& series = series_at(impl_->state, series_id);
    require(index == first_unreserved(series), "attempt is already consumed, skipped or exhausted");
    auto& attempt = attempt_at(series, index);
    attempt.reserved = true;
    attempt.outcome = AttemptOutcome::running;
    attempt.grouped = reserve_group;
    if (!reserve_group) impl_->durable();
    else if (impl_->covered_series != series_id) impl_->rewrite(series_id, index);
}

bool MinerLedger::extend_window(std::uint64_t series_id) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    require(!impl_->poisoned, "ledger is poisoned");
    const auto& w = impl_->window;
    if (w.remaining || !w.next_id || w.next_id != impl_->state.next_id ||
        impl_->covered_series != series_id || impl_->covered_from != 0)
        return false;
    const auto* series = find_series(impl_->state, series_id);
    if (!series || w.fingerprint != series->fingerprint || series->job_series + 1 != w.next_series ||
        series->id + 1 != w.next_id || series->attempts.back().outcome != AttemptOutcome::running)
        return false;
    for (const auto& a : series->attempts)
        if (!a.reserved || (a.outcome != AttemptOutcome::miss && a.outcome != AttemptOutcome::running))
            return false;
    // The snapshot includes the current running suffix. Only its counters
    // advance by up to seven more series, preserving the 512-attempt limit.
    // claim() can use that coverage only after all current slots miss.
    impl_->rewrite(series_id, 0, true);
    return impl_->window.remaining != 0;
}

void MinerLedger::finish(std::uint64_t series_id, std::uint32_t index, AttemptOutcome outcome) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    require(!impl_->poisoned, "ledger is poisoned");
    auto& series = series_at(impl_->state, series_id);
    auto& attempt = attempt_at(series, index);
    const bool computed = attempt.reserved && attempt.outcome == AttemptOutcome::running &&
                          (outcome == AttemptOutcome::found || outcome == AttemptOutcome::miss ||
                           outcome == AttemptOutcome::cancelled || outcome == AttemptOutcome::error);
    const bool discard = attempt.reserved && attempt.outcome == AttemptOutcome::found &&
                         !attempt.intent && outcome == AttemptOutcome::discarded;
    require(computed || discard, "invalid attempt completion transition");
    attempt.outcome = outcome;
    if (outcome == AttemptOutcome::miss && impl_->covered_series == series_id &&
        index >= impl_->covered_from) {
        if (series_settled(series)) {
            const bool all_missed = impl_->window.remaining && std::all_of(
                series.attempts.begin(), series.attempts.end(),
                [](const AttemptRec& a) { return a.outcome == AttemptOutcome::miss; });
            drop_settled(impl_->state);
            impl_->window.previous_missed = all_missed;
        }
        return;
    }
    // A hit, intent or ACK invalidates speculative coverage. Its checkpoint
    // still records every already reserved slot as consumed. Coalesce only
    // grouped misses while a sibling is running. Recovery treats those slots
    // as interrupted. The last completion writes the exact prefix, and the
    // next reservation still has to re-establish coverage for unseen slots.
    if (outcome == AttemptOutcome::miss && attempt.grouped &&
        std::any_of(series.attempts.begin(), series.attempts.end(), [](const AttemptRec& a) {
            return a.reserved && a.grouped && a.outcome == AttemptOutcome::running;
        })) {
        impl_->pending_misses = true;
        return;
    }
    impl_->durable();
}

void MinerLedger::intent(std::uint64_t series_id, std::uint32_t index, std::uint64_t connection, int request_id) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    require(request_id > 0, "request id must be positive");
    require(connection == impl_->state.connection && connection > 0, "send belongs to a different connection");
    auto& attempt = attempt_at(series_at(impl_->state, series_id), index);
    require(attempt.reserved && attempt.outcome == AttemptOutcome::found && !attempt.intent,
            "send requires an unsent found attempt");
    require(!impl_->archived_requests.count(request_id), "request id was already used in this connection");
    for (const auto& series : impl_->state.open)
        for (const auto& prior : series.attempts)
            require(prior.connection != connection || prior.request_id != request_id,
                    "request id was already used in this connection");
    attempt.intent = true;
    attempt.connection = connection;
    attempt.request_id = request_id;
    attempt.outcome = AttemptOutcome::intent;
    impl_->durable();
}

void MinerLedger::response(std::uint64_t series_id, std::uint32_t index, std::uint64_t connection,
                           int request_id, bool accepted) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    auto& attempt = attempt_at(series_at(impl_->state, series_id), index);
    require(attempt.outcome == AttemptOutcome::intent && attempt.intent && !attempt.responded &&
                !attempt.uncertain && attempt.connection == connection && attempt.request_id == request_id &&
                connection == impl_->state.connection && request_id > 0,
            "response does not match a live pending intent");
    attempt.responded = true;
    attempt.accepted = accepted;
    attempt.outcome = accepted ? AttemptOutcome::accepted : AttemptOutcome::rejected;
    impl_->durable();
}

void MinerLedger::uncertain(std::uint64_t series_id, std::uint32_t index) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    auto& attempt = attempt_at(series_at(impl_->state, series_id), index);
    require(attempt.outcome == AttemptOutcome::intent && attempt.intent && !attempt.responded,
            "only a pending intent can become uncertain");
    attempt.uncertain = true;
    attempt.outcome = AttemptOutcome::uncertain;
    impl_->durable();
}

void MinerLedger::lose_connection(std::uint64_t connection) {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    bool changed = false;
    for (auto& series : impl_->state.open) {
        for (auto& attempt : series.attempts) {
            if (attempt.connection == connection && attempt.outcome == AttemptOutcome::intent &&
                attempt.intent && !attempt.responded) {
                attempt.uncertain = true;
                attempt.outcome = AttemptOutcome::uncertain;
                changed = true;
            }
        }
    }
    if (changed || impl_->covered_series || impl_->pending_misses) impl_->durable();
}

bool MinerLedger::healthy() const noexcept {
    return impl_ && !impl_->poisoned;
}
std::uint64_t MinerLedger::bytes() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->bytes;
}
std::uint64_t MinerLedger::frames() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    return impl_->frames;
}

FoldedAttempts MinerLedger::folded() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    if (impl_->poisoned) invalid("ledger is poisoned");
    return impl_->state.folded;
}

std::string MinerLedger::report_json() const {
    std::lock_guard<std::mutex> lock(impl_->mutex);
    std::ostringstream out;
    out << "{\"schema\":\"" << domain << "\",\"bytes\":" << impl_->bytes
        << ",\"frames\":" << impl_->frames << ",\"connection\":" << impl_->state.connection
        << ",\"jobs\":" << impl_->state.jobs.size() << ",\"open\":[";
    bool first = true;
    for (const auto& series : impl_->state.open) {
        if (!first) out << ',';
        first = false;
        std::size_t uncertain = 0;
        for (const auto& attempt : series.attempts)
            if (attempt.uncertain || (attempt.intent && !attempt.responded)) ++uncertain;
        out << "{\"job_id\":\"" << json_escape(series.job_id) << "\",\"series\":" << series.id
            << ",\"next\":" << first_unreserved(series) << ",\"uncertain\":" << uncertain << '}';
    }
    out << ']';
    const auto& totals = impl_->state.folded;
    if (!impl_->poisoned && folded_count(totals))
        out << ",\"folded\":{\"misses\":" << totals.misses << ",\"accepted\":" << totals.accepted
            << ",\"cancelled\":" << totals.cancelled
            << ",\"rejected\":" << totals.rejected << ",\"discarded\":" << totals.discarded
            << ",\"interrupted\":" << totals.interrupted << ",\"errors\":" << totals.errors << '}';
    out << '}';
    return out.str();
}

} // namespace neuro::host
