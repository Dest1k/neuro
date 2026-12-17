// SPDX-License-Identifier: MIT
#include "neuro/miner_engine.hpp"
#include "neuro/pearl_input.hpp"
#include "neuro/pearl_proof.hpp"
#include "neuro/pool_session.hpp"
#include "neuro/pool_wire.hpp"
#include "fixtures/pearl_golden.hpp"
#include "fixtures/proof_golden.hpp"

#include <atomic>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace {
namespace fs = std::filesystem;
using namespace neuro::host;
using namespace neuro::wire;
std::atomic<std::size_t> checks{0};
#ifdef _WIN32
using NativeSocket = SOCKET;
constexpr NativeSocket bad_socket = INVALID_SOCKET;
#else
using NativeSocket = int;
constexpr NativeSocket bad_socket = -1;
#endif

void require(bool value, const std::string& message) {
    if (!value) throw std::runtime_error(message);
    ++checks;
}

struct Socket {
    NativeSocket fd = bad_socket;
    explicit Socket(NativeSocket value = bad_socket) : fd(value) {}
    Socket(const Socket&) = delete;
    Socket& operator=(const Socket&) = delete;
    Socket(Socket&& other) noexcept : fd(other.fd) { other.fd = bad_socket; }
    ~Socket() {
        if (fd == bad_socket) return;
#ifdef _WIN32
        closesocket(fd);
#else
        ::close(fd);
#endif
    }
};

struct Listener {
    Socket socket;
    int port = 0;
    Listener() {
        socket.fd = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        require(socket.fd != bad_socket, "listen socket");
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        address.sin_port = 0;
        require(::bind(socket.fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) == 0, "bind");
        require(::listen(socket.fd, 1) == 0, "listen");
#ifdef _WIN32
        int length = sizeof(address);
#else
        socklen_t length = sizeof(address);
#endif
        require(::getsockname(socket.fd, reinterpret_cast<sockaddr*>(&address), &length) == 0, "port");
        port = ntohs(address.sin_port);
    }
    Socket accept_one() {
        Socket client(::accept(socket.fd, nullptr, nullptr));
        require(client.fd != bad_socket, "accept");
        return client;
    }
};

void send_all(NativeSocket fd, const std::string& bytes) {
    std::size_t at = 0;
    while (at < bytes.size()) {
#ifdef _WIN32
        const int wrote = ::send(fd, bytes.data() + at, static_cast<int>(bytes.size() - at), 0);
#else
        const auto wrote = ::send(fd, bytes.data() + at, bytes.size() - at, MSG_NOSIGNAL);
#endif
        if (wrote <= 0) throw std::runtime_error("test peer send failed");
        at += static_cast<std::size_t>(wrote);
    }
}

std::string read_frame(NativeSocket fd, std::size_t cap) {
    std::string data;
    char buffer[8192];
    while (data.find('\n') == std::string::npos) {
        if (data.size() > cap) throw std::runtime_error("test frame exceeded the outbound cap");
#ifdef _WIN32
        const int got = ::recv(fd, buffer, static_cast<int>(sizeof(buffer)), 0);
#else
        const auto got = ::recv(fd, buffer, sizeof(buffer), 0);
#endif
        if (got <= 0) break;
        data.append(buffer, static_cast<std::size_t>(got));
    }
    return data;
}

std::string quoted_field(const std::string& line, const char* key) {
    const auto marker = std::string("\"") + key + "\":\"";
    const auto at = line.find(marker);
    if (at == std::string::npos) return {};
    const auto begin = at + marker.size();
    const auto end = line.find('"', begin);
    if (end == std::string::npos) return {};
    return line.substr(begin, end - begin);
}

void write_file(const fs::path& path, const std::string& bytes) {
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output || !output.write(bytes.data(), static_cast<std::streamsize>(bytes.size())))
        throw std::runtime_error("cannot write decode input");
}

int decode_status(const fs::path& script, const fs::path& plain, const fs::path& wire, const char* mode) {
#ifdef _WIN32
    const char* python = "python";
#else
    const char* python = "python3";
#endif
    const std::string command = std::string(python) + " \"" + script.string() + "\" \"" + plain.string() +
                                "\" \"" + wire.string() + "\" " + mode;
    const int status = std::system(command.c_str());
    if (status == -1) return -1;
#ifdef _WIN32
    return status;
#else
    if (!WIFEXITED(status)) return -1;
    return WEXITSTATUS(status);
#endif
}

std::string one_proof() {
    const auto& fixture = neuro::pearl_golden::fixtures[1];
    const auto& golden = neuro::proof_golden::fixtures[1];
    require(std::string(fixture.name) == golden.name, "proof fixture order");
    neuro::pearl::Request request;
    request.shape = fixture.shape;
    request.cert_version = fixture.cert_version;
    request.header.assign(fixture.header.begin(), fixture.header.end());
    request.seed.assign(fixture.seed.begin(), fixture.seed.end());
    const auto input = neuro::pearl::prepare_zero_b(request);
    return neuro::proof::build_plain(request, input, {golden.winner.row, golden.winner.col});
}

void record_pieces(std::size_t payload) {
    bool rejected = false;
    try { (void)tls_record_pieces(1, 0); }
    catch (const std::invalid_argument&) { rejected = true; }
    require(rejected, "a zero tls record limit must be rejected");
    const auto pieces = tls_record_pieces(payload, 16384);
    std::size_t sum = 0;
    require(pieces.size() > 1, "a proof above 16384 bytes must be split");
    for (const auto piece : pieces) {
        require(piece > 0 && piece <= 16384, "tls piece exceeds cbMaximumMessage");
        sum += piece;
    }
    require(sum == payload, "tls pieces must cover the share");
}

struct PeerResult {
    std::string frame;
    std::string error;
};

void roundtrip(const std::string& plain, bool gzip, const fs::path& directory, const fs::path& script,
               std::size_t& plain_chars, std::size_t& wire_chars) {
    const std::string line = submit_message(2, "fixture-job", plain, gzip);
    require(line.find("{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"mining.submit\",\"params\":{\"job_id\":\"fixture-job\",\"plain_proof\":\"") == 0,
            "submit JSON must match the donor field order");
    require(line.size() >= 6 && line.find("\",\"hs\":0}") != std::string::npos, "submit hashrate stays zero");
    const auto wire = quoted_field(line, "plain_proof");
    require(!wire.empty(), "submit is missing plain_proof");
    plain_chars = plain.size();
    wire_chars = wire.size();
    if (gzip) require(wire != plain && wire == proof_wire_payload(plain, true), "gzip must be applied once");
    else require(wire == plain, "plain submit must keep the raw proof");
    require(line.size() + 1 <= max_outbound_share_bytes, "real submit exceeds the outbound share bound");
    require(line.size() > max_message_bytes || gzip, "plain fixture submit must exceed the inbound cap");

    Listener listener;
    PeerResult peer_result;
    std::thread peer([&] {
        try {
            Socket client = listener.accept_one();
            peer_result.frame = read_frame(client.fd, max_outbound_share_bytes);
            const auto received = quoted_field(peer_result.frame, "plain_proof");
            write_file(directory / "plain.b64", plain);
            write_file(directory / "wire.b64", received);
            if (decode_status(script, directory / "plain.b64", directory / "wire.b64", gzip ? "gzip" : "plain") != 0)
                throw std::runtime_error("receiver did not decode the proof");
            send_all(client.fd, "{\"id\":2,\"result\":true,\"error\":null}\n");
        } catch (const std::exception& error) {
            peer_result.error = error.what();
        }
    });
    try {
        PoolSession session(SessionConfig{"127.0.0.1", listener.port, false});
        session.connect();
        session.send_line(line);
        std::optional<std::string> ack;
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(10);
        while (!ack && std::chrono::steady_clock::now() < deadline) ack = session.recv_line(200);
        require(ack.has_value(), "local receiver did not ack");
        const auto message = parse_message(*ack);
        require(message.kind == MessageKind::response && message.response.id == 2 && message.response.accepted,
                "local ack is not a positive submit response");
        session.close();
    } catch (...) {
        peer.join();
        throw;
    }
    peer.join();
    require(peer_result.error.empty(), "local receiver failed");
    require(peer_result.frame.find("\"method\":\"mining.submit\"") != std::string::npos, "receiver saw a submit");
}

void receive_and_reconnect() {
    Listener listener;
    PoolSession session(SessionConfig{"127.0.0.1", listener.port, false});
    session.connect();
    {
        Socket sender = listener.accept_one();
        send_all(sender.fd, "first\r\nsecond\npar");
        require(session.recv_line(1000) == "first", "CRLF frame not received");
        require(session.recv_line(1000) == "second", "coalesced frame lost");
        require(!session.recv_line(15), "fragment emitted without LF");
        send_all(sender.fd, "tial\nstale");
        require(session.recv_line(1000) == "partial", "partial frame lost after timeout");
    }
    bool closed = false;
    try { (void)session.recv_line(1000); }
    catch (const std::runtime_error&) { closed = true; }
    require(closed, "EOF with unfinished bytes must close the session");
    session.connect();
    Socket next = listener.accept_one();
    send_all(next.fd, "fresh\n");
    require(session.recv_line(1000) == "fresh", "reconnect retained the old partial line");
    session.close();
    session.close();
}

void receive_wakeup() {
    using namespace std::chrono_literals;
    using Clock = std::chrono::steady_clock;
    Listener listener;
    PoolSession session(SessionConfig{"127.0.0.1", listener.port, false});
    static_assert(noexcept(session.wake_receive()));
    session.connect();
    Socket sender = listener.accept_one();

    // Queue insertion can race the gap between checking the queue and waiting.
    session.wake_receive();
    const auto start = Clock::now();
    require(!session.recv_line(4000) && Clock::now() - start < 2s, "wake before receive was lost");
    send_all(sender.fd, "par");
    const auto idle = Clock::now();
    require(!session.recv_line(60) && Clock::now() - idle >= 30ms,
            "consumed wake kept receive ready or returned a fragment");

    auto signal = std::async(std::launch::async, [&session] {
        std::this_thread::sleep_for(40ms);
        const auto sent = Clock::now();
        session.wake_receive();
        return sent;
    });
    const auto line = session.recv_line(4000);
    const auto returned = Clock::now();
    const auto sent = signal.get();
    require(!line && sent <= returned && returned - sent < 2s, "wake missed a waiting receive");

    send_all(sender.fd, "tial\nnotify\n");
    require(session.recv_line(1000) == "partial", "wake lost a fragment");
    session.wake_receive();
    require(session.recv_line(1000) == "notify", "wake took priority over a complete frame");
}

void stalled_send() {
    Listener listener;
    PoolSession session(SessionConfig{"127.0.0.1", listener.port, false});
    session.connect();
    Socket sink = listener.accept_one();
    // With no consumer the TCP receive window closes. A separate bounded
    // watchdog is supplied by the existing CTest timeout.
    const std::string share(max_outbound_share_bytes - 1, 's');
    const auto start = std::chrono::steady_clock::now();
    bool timed_out = false;
    try {
        for (int i = 0; i < 32; ++i) session.send_line(share);
    } catch (const std::runtime_error& error) {
        timed_out = std::string(error.what()) == "pool send timed out";
    }
    require(timed_out, "blocked peer must trigger a send timeout");
    require(std::chrono::steady_clock::now() - start < std::chrono::seconds(12), "send exceeded budget");
    bool closed = false;
    try { (void)session.recv_line(0); }
    catch (const std::runtime_error&) { closed = true; }
    require(closed, "send timeout must release the socket");
}

void cap_cases() {
    Listener inbound;
    std::thread peer([&] {
        try {
            Socket client = inbound.accept_one();
            send_all(client.fd, std::string(70000, 'B'));
        } catch (...) {}
    });
    bool inbound_rejected = false;
    try {
        PoolSession session(SessionConfig{"127.0.0.1", inbound.port, false});
        session.connect();
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
        while (std::chrono::steady_clock::now() < deadline) (void)session.recv_line(200);
    } catch (const std::exception& error) {
        inbound_rejected = std::string(error.what()).find("65535") != std::string::npos;
    }
    peer.join();
    require(inbound_rejected, "inbound text above 65535 bytes must still be rejected");

    Listener outbound;
    std::thread sink([&] {
        try {
            Socket client = outbound.accept_one();
            (void)read_frame(client.fd, max_outbound_share_bytes);
        } catch (...) {}
    });
    bool outbound_rejected = false;
    try {
        PoolSession session(SessionConfig{"127.0.0.1", outbound.port, false});
        session.connect();
        session.send_line(std::string(max_outbound_share_bytes, 'A'));
    } catch (const std::exception& error) {
        outbound_rejected = std::string(error.what()).find("proof bound") != std::string::npos;
    }
    sink.join();
    require(outbound_rejected, "a share above the proof bound must be rejected");

    Listener wide;
    std::string got;
    std::thread reader([&] {
        try {
            Socket client = wide.accept_one();
            got = read_frame(client.fd, max_outbound_share_bytes);
        } catch (...) {}
    });
    {
        PoolSession session(SessionConfig{"127.0.0.1", wide.port, false});
        session.connect();
        session.send_line(std::string(70000, 'C'));
        session.close();
    }
    reader.join();
    require(got.size() == 70001 && got.back() == '\n', "plain transport must carry a share above 65535 bytes");
}

} // namespace

int main() {
    try {
#ifdef _WIN32
        WSADATA data{};
        require(WSAStartup(MAKEWORD(2, 2), &data) == 0, "winsock");
#endif
        const auto directory = fs::temp_directory_path() /
            ("neuro-pool-session-check-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
        require(fs::create_directory(directory), "isolated temporary directory");
        const auto script = directory / "decode.py";
        write_file(script,
                   "import base64, gzip, pathlib, sys\n"
                   "plain = base64.b64decode(pathlib.Path(sys.argv[1]).read_bytes(), validate=True)\n"
                   "wire = base64.b64decode(pathlib.Path(sys.argv[2]).read_bytes(), validate=True)\n"
                   "raw = gzip.decompress(wire) if sys.argv[3] == 'gzip' else wire\n"
                   "sys.exit(0 if raw == plain else 2)\n");
        receive_and_reconnect();
        receive_wakeup();
        stalled_send();
        cap_cases();
        const auto plain = one_proof();
        require(plain.size() > max_message_bytes, "fixture proof must exceed the inbound line cap");
        record_pieces(plain.size());
        std::size_t plain_chars = 0, gzip_chars = 0, wire_plain = 0, wire_gzip = 0;
        roundtrip(plain, false, directory, script, plain_chars, wire_plain);
        roundtrip(plain, true, directory, script, gzip_chars, wire_gzip);
        fs::remove_all(directory);
        std::cout << "pool session checks: " << checks.load()
                  << " plain_b64=" << plain_chars
                  << " gzip_b64=" << wire_gzip
                  << " inbound_cap=" << max_message_bytes
                  << " outbound_cap=" << max_outbound_share_bytes
                  << " local_ack=plain,gzip\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
