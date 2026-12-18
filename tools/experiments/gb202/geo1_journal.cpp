// SPDX-License-Identifier: MIT
// Use the native v1 parser without opening SearchJournal, which would append
// recovery records to an unfinished file. Keep this experiment standalone.
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC diagnostic ignored "-Wsubobject-linkage"
#endif
#include "../../../native/host/search_journal.cpp"

#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace {
using neuro::host::Kind;
using neuro::host::Reader;
using neuro::host::State;
using neuro::host::apply;
using neuro::host::digest;
using neuro::host::quote;
using Bytes = std::vector<std::uint8_t>;

struct Journal {
    State state;
    std::vector<std::string> frames;
};

Bytes read_file(const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    if (!input) throw std::runtime_error("cannot read journal copy");
    const auto size = input.tellg();
    if (size <= 0 || size > static_cast<std::streamoff>(neuro::host::max_file_bytes))
        throw std::runtime_error("invalid journal size");
    Bytes data(static_cast<std::size_t>(size));
    input.seekg(0);
    input.read(reinterpret_cast<char*>(data.data()), size);
    if (!input || input.peek() != std::char_traits<char>::eof() || input.bad())
        throw std::runtime_error("cannot read complete journal copy");
    return data;
}

const char* kind_name(Kind kind) {
    switch (kind) {
    case Kind::header: return "header";
    case Kind::connection: return "connection";
    case Kind::work: return "work";
    case Kind::binding: return "binding";
    case Kind::begin: return "begin";
    case Kind::finish: return "finish";
    case Kind::intent: return "intent";
    case Kind::response: return "response";
    case Kind::uncertain: return "uncertain";
    case Kind::recover: return "recover";
    }
    throw std::runtime_error("unknown frame kind");
}

// Project the state immediately after apply(), before a later response,
// recovery or rebind changes it. Recover has no wire request fields.
std::string project(const Bytes& payload, const State& state, std::uint64_t sequence) {
    Reader input{payload};
    const auto kind = static_cast<Kind>(input.u8());
    std::ostringstream out;
    out << "{\"sequence\":" << sequence << ",\"kind\":" << quote(kind_name(kind));
    if (kind == Kind::connection) {
        out << ",\"connection\":" << state.connection;
    } else if (kind != Kind::header) {
        const auto id = input.u32();
        const auto& work = state.works.at(id - 1);
        out << ",\"work_id\":" << id;
        if (kind == Kind::work || kind == Kind::binding) {
            out << ",\"connection\":" << work.last_connection;
        } else {
            const auto index = input.u32();
            const auto& attempt = work.attempts.at(index);
            out << ",\"index\":" << index
                << ",\"outcome\":" << quote(neuro::host::outcome_name(attempt.outcome));
            if (kind == Kind::intent || kind == Kind::response)
                out << ",\"connection\":" << attempt.connection << ",\"request_id\":" << attempt.request_id;
        }
    }
    out << '}';
    return out.str();
}

Journal read_journal(const std::filesystem::path& path, const std::string& expected_scope) {
    const auto data = read_file(path);
    Journal result;
    Reader input{data};
    std::uint64_t sequence = 0;
    neuro::host::Hash previous{};
    while (input.position < data.size()) {
        const auto start = input.position;
        const auto size = input.u32();
        if (!size || size > neuro::host::max_payload_bytes) throw std::runtime_error("invalid frame length");
        if (size + 72 > data.size() - start - 4) throw std::runtime_error("truncated journal frame");
        if (input.u64() != sequence + 1 || sequence >= neuro::host::max_frames)
            throw std::runtime_error("invalid frame sequence");
        neuro::host::Hash parent{};
        input.bytes(parent);
        if (parent != previous) throw std::runtime_error("broken frame chain");
        const Bytes payload(input.data.begin() + static_cast<std::ptrdiff_t>(input.position),
                            input.data.begin() + static_cast<std::ptrdiff_t>(input.position + size));
        input.position += size;
        const Bytes signed_frame(input.data.begin() + static_cast<std::ptrdiff_t>(start),
                                 input.data.begin() + static_cast<std::ptrdiff_t>(input.position));
        neuro::host::Hash recorded{};
        input.bytes(recorded);
        if (recorded != digest(signed_frame)) throw std::runtime_error("journal checksum mismatch");
        apply(payload, result.state);
        result.frames.push_back(project(payload, result.state, sequence + 1));
        previous = recorded;
        ++sequence;
    }
    if (result.state.scope != expected_scope)
        throw std::runtime_error("peer scope differs from existing journal");
    return result;
}

void write_attempt(const neuro::host::Attempt& attempt, std::uint32_t index) {
    std::cout << "{\"index\":" << index << ",\"outcome\":" << quote(neuro::host::outcome_name(attempt.outcome))
              << ",\"connection\":" << attempt.connection << ",\"generation\":" << attempt.generation
              << ",\"request_id\":" << attempt.request_id << '}';
}

bool same_input(const State& state) {
    if (state.works.size() != 2) return false;
    const auto& a = state.works[0];
    const auto& b = state.works[1];
    auto normalized = b.job;
    normalized.shape.cols = a.job.shape.cols;
    return a.seed == b.seed && neuro::host::same_work(a.job, normalized);
}

void write_journal(const Journal& journal) {
    std::cout << "{\"schema\":\"neuro.geo1_journal_projection.v1\",\"same_input\":"
              << (same_input(journal.state) ? "true" : "false")
              << ",\"connection\":" << journal.state.connection << ",\"works\":[";
    for (std::size_t i = 0; i < journal.state.works.size(); ++i) {
        const auto& work = journal.state.works[i];
        if (i) std::cout << ',';
        std::cout << "{\"work_id\":" << i + 1
                  << ",\"cert_version\":" << work.job.cert_version
                  << ",\"shape\":[" << work.job.shape.rows << ',' << work.job.shape.cols << ']'
                  << ",\"limit\":" << work.limit
                  << ",\"last_connection\":" << work.last_connection
                  << ",\"next_attempt\":" << work.attempts.size() << ",\"attempts\":[";
        for (std::size_t index = 0; index < work.attempts.size(); ++index) {
            if (index) std::cout << ',';
            write_attempt(work.attempts[index], static_cast<std::uint32_t>(index));
        }
        std::cout << "]}";
    }
    std::cout << "],\"frames\":[";
    for (std::size_t i = 0; i < journal.frames.size(); ++i) {
        if (i) std::cout << ',';
        std::cout << journal.frames[i];
    }
    std::cout << "]}\n";
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 4 || std::string(argv[2]) != "--scope" || !*argv[3])
            throw std::invalid_argument("usage: geo1_journal <journal-copy> --scope EXPECTED");
        const auto journal = read_journal(argv[1], argv[3]);
        write_journal(journal);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "geo1_journal: " << error.what() << '\n';
        return 1;
    }
}
