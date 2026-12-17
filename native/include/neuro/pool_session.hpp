// SPDX-License-Identifier: MIT
#pragma once

#include <memory>
#include <optional>
#include <string>
#include <string_view>

namespace neuro::wire {

struct SessionConfig {
    std::string host;
    int port = 0;
    bool tls = false;
};

// One pool connection. LoopbackPool stays the only donor-socket path.
// Plain TCP is available everywhere. TLS on Windows uses Schannel and the
// system trust store, including the server name. A Linux build without
// OpenSSL headers refuses TLS with an explicit error instead of skipping
// the certificate check. The configured host is the only name resolved.
class PoolTransport {
public:
    virtual ~PoolTransport() = default;
    virtual void connect() = 0;
    virtual void close() noexcept = 0;
    virtual void send_line(std::string_view line) = 0;
    // nullopt is a timeout. A lost connection throws.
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
    std::optional<std::string> recv_line(int timeout_ms) override;
    static bool tls_linked() noexcept;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace neuro::wire
