// SPDX-License-Identifier: MIT
#pragma once

#include <algorithm>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace neuro::wire {

// Pieces of one TLS plaintext. Every piece is at most `maximum`, which the
// caller sets from Schannel cbMaximumMessage. An empty payload has no pieces.
inline std::vector<std::size_t> tls_record_pieces(std::size_t payload, std::size_t maximum) {
    if (maximum == 0) throw std::invalid_argument("tls record limit is zero");
    std::vector<std::size_t> pieces;
    std::size_t offset = 0;
    while (offset < payload) {
        const auto piece = std::min(maximum, payload - offset);
        pieces.push_back(piece);
        offset += piece;
    }
    return pieces;
}

struct SessionConfig {
    std::string host;
    int port = 0;
    bool tls = false;
};

// One pool connection. LoopbackPool stays the only donor-socket path.
// Plain TCP is available everywhere. Windows TLS uses Schannel TLS 1.2,
// the system trust store, revocation checking and the configured server name.
// Linux with NEURO_OPENSSL uses TLS 1.2+ and verifies the certificate chain
// and the configured DNS or IP subjectAltName against the default trust store.
// A request for TLS never falls back to plaintext, even in a non-TLS build.
// Socket I/O shares a 10 s connect/handshake budget and a 5 s
// per-frame send budget. A transport exception closes the session.
class PoolTransport {
public:
    virtual ~PoolTransport() = default;
    virtual void connect() = 0;
    virtual void close() noexcept = 0;
    virtual void send_line(std::string_view line) = 0;
    // A compute thread may signal while connected or reconnecting. This
    // interrupts only a read wait, never a handshake or write. Transports
    // without an interrupt retain the bounded receive timeout.
    virtual void wake_receive() noexcept {}
    // nullopt means timeout or local wake. A lost connection throws.
    virtual std::optional<std::string> recv_line(int timeout_ms) = 0;
};

class PoolSession final : public PoolTransport {
public:
    explicit PoolSession(SessionConfig config);
    ~PoolSession() override;
    PoolSession(const PoolSession&) = delete;
    PoolSession& operator=(const PoolSession&) = delete;

    void connect() override;
    void close() noexcept override;
    void send_line(std::string_view line) override;
    void wake_receive() noexcept override;
    std::optional<std::string> recv_line(int timeout_ms) override;
    static bool tls_linked() noexcept;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace neuro::wire
