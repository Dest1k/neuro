// SPDX-License-Identifier: MIT
#include "neuro/pool_session.hpp"
#include "neuro/pool_wire.hpp"

#include <cstring>
#include <stdexcept>
#include <utility>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef SECURITY_WIN32
#define SECURITY_WIN32
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <schannel.h>
#include <security.h>
#include <wincrypt.h>
#else
#include <cerrno>
#include <cstring>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

namespace neuro::wire {
namespace {
[[noreturn]] void failed(const char* message) { throw std::runtime_error(message); }

#ifdef _WIN32
struct WsaOnce {
    WsaOnce() {
        WSADATA data{};
        if (WSAStartup(MAKEWORD(2, 2), &data) != 0) failed("winsock startup failed");
    }
};
WsaOnce& wsa() {
    static WsaOnce once;
    return once;
}

std::wstring wide_host(const std::string& host) {
    if (host.empty() || host.size() > 253) failed("pool endpoint is incomplete");
    const int chars = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, host.data(),
                                          static_cast<int>(host.size()), nullptr, 0);
    if (chars <= 0) failed("pool host is not a name");
    std::wstring out(static_cast<std::size_t>(chars), L'\0');
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, host.data(), static_cast<int>(host.size()),
                        out.data(), chars);
    return out;
}

void send_all(SOCKET sock, const char* data, std::size_t size) {
    while (size) {
        const int wrote = ::send(sock, data, static_cast<int>(size), 0);
        if (wrote <= 0) failed("pool connection lost");
        data += wrote;
        size -= static_cast<std::size_t>(wrote);
    }
}

bool wait_read(SOCKET sock, int timeout_ms) {
    fd_set read;
    FD_ZERO(&read);
    FD_SET(sock, &read);
    timeval tv{};
    tv.tv_sec = timeout_ms / 1000;
    tv.tv_usec = (timeout_ms % 1000) * 1000;
    const int ready = ::select(0, &read, nullptr, nullptr, &tv);
    if (ready == 0) return false;
    if (ready < 0) failed("pool connection lost");
    return true;
}

void verify_server(PCCERT_CONTEXT cert, const std::wstring& host) {
    if (!cert) failed("tls peer certificate is missing");
    CERT_CHAIN_PARA para{};
    para.cbSize = sizeof(para);
    PCCERT_CHAIN_CONTEXT chain = nullptr;
    if (!CertGetCertificateChain(nullptr, cert, nullptr, cert->hCertStore, &para,
                                 CERT_CHAIN_REVOCATION_CHECK_CHAIN_EXCLUDE_ROOT, nullptr, &chain))
        failed("tls certificate chain failed");
    struct ChainGuard {
        PCCERT_CHAIN_CONTEXT chain;
        ~ChainGuard() { if (chain) CertFreeCertificateChain(chain); }
    } guard{chain};
    auto mask = chain->TrustStatus.dwErrorStatus;
    mask &= ~(CERT_TRUST_REVOCATION_STATUS_UNKNOWN | CERT_TRUST_IS_OFFLINE_REVOCATION);
    if (mask != 0) failed("tls certificate is not trusted");
    CERT_CHAIN_POLICY_PARA policy{};
    policy.cbSize = sizeof(policy);
    HTTPSPolicyCallbackData ssl{};
    ssl.cbSize = sizeof(ssl);
    ssl.dwAuthType = AUTHTYPE_SERVER;
    ssl.pwszServerName = const_cast<wchar_t*>(host.c_str());
    policy.pvExtraPolicyPara = &ssl;
    CERT_CHAIN_POLICY_STATUS status{};
    status.cbSize = sizeof(status);
    if (!CertVerifyCertificateChainPolicy(CERT_CHAIN_POLICY_SSL, chain, &policy, &status))
        failed("tls hostname check failed");
    const auto error = status.dwError;
    const bool revocation_unknown = error == CRYPT_E_NO_REVOCATION_CHECK ||
                                    error == CRYPT_E_REVOCATION_OFFLINE ||
                                    error == CERT_E_REVOCATION_FAILURE;
    if (error != ERROR_SUCCESS && !revocation_unknown) failed("tls hostname check failed");
}
#else
void send_all(int fd, const char* data, std::size_t size) {
    while (size) {
        const auto wrote = ::send(fd, data, size, MSG_NOSIGNAL);
        if (wrote < 0) {
            if (errno == EINTR) continue;
            failed("pool connection lost");
        }
        if (wrote == 0) failed("pool connection lost");
        data += wrote;
        size -= static_cast<std::size_t>(wrote);
    }
}
#endif

std::optional<std::string> take_line(std::string& buffer) {
    const auto pos = buffer.find('\n');
    if (pos == std::string::npos) {
        if (buffer.size() > max_message_bytes) failed("pool message exceeds 65535 bytes");
        return std::nullopt;
    }
    std::string line = buffer.substr(0, pos);
    buffer.erase(0, pos + 1);
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.size() > max_message_bytes) failed("pool message exceeds 65535 bytes");
    return line;
}
} // namespace

struct PoolSession::Impl {
    SessionConfig config;
    std::string plain;
#ifdef _WIN32
    SOCKET sock = INVALID_SOCKET;
    bool tls = false;
    CredHandle cred{};
    CtxtHandle ctx{};
    bool have_cred = false;
    bool have_ctx = false;
    bool sizes_ready = false;
    SecPkgContext_StreamSizes sizes{};
    std::vector<char> encrypted;
    std::wstring host_wide;
#else
    int fd = -1;
#endif

    explicit Impl(SessionConfig value) : config(std::move(value)) {}
    ~Impl() { close(); }

    void close() noexcept {
#ifdef _WIN32
        if (have_ctx) {
            DeleteSecurityContext(&ctx);
            have_ctx = false;
        }
        if (have_cred) {
            FreeCredentialsHandle(&cred);
            have_cred = false;
        }
        sizes_ready = false;
        encrypted.clear();
        if (sock != INVALID_SOCKET) {
            ::closesocket(sock);
            sock = INVALID_SOCKET;
        }
#else
        if (fd >= 0) {
            ::close(fd);
            fd = -1;
        }
#endif
        plain.clear();
#ifdef _WIN32
        tls = false;
#endif
    }

#ifdef _WIN32
    void tcp_connect() {
        (void)wsa();
        if (config.host.empty() || config.port <= 0 || config.port > 65535) failed("pool endpoint is incomplete");
        addrinfo hints{};
        hints.ai_socktype = SOCK_STREAM;
        hints.ai_family = AF_UNSPEC;
        hints.ai_protocol = IPPROTO_TCP;
        addrinfo* result = nullptr;
        const auto port = std::to_string(config.port);
        if (getaddrinfo(config.host.c_str(), port.c_str(), &hints, &result) != 0)
            failed("pool name did not resolve");
        struct Guard {
            addrinfo* p;
            ~Guard() { if (p) freeaddrinfo(p); }
        } guard{result};
        SOCKET opened = INVALID_SOCKET;
        for (auto* it = result; it; it = it->ai_next) {
            opened = ::socket(it->ai_family, it->ai_socktype, it->ai_protocol);
            if (opened == INVALID_SOCKET) continue;
            if (::connect(opened, it->ai_addr, static_cast<int>(it->ai_addrlen)) == 0) break;
            ::closesocket(opened);
            opened = INVALID_SOCKET;
        }
        if (opened == INVALID_SOCKET) failed("pool connection failed");
        BOOL one = TRUE;
        ::setsockopt(opened, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&one), sizeof(one));
        sock = opened;
    }

    void handshake() {
        host_wide = wide_host(config.host);
        SCHANNEL_CRED cred_data{};
        cred_data.dwVersion = SCHANNEL_CRED_VERSION;
        cred_data.dwFlags = SCH_CRED_AUTO_CRED_VALIDATION | SCH_CRED_NO_DEFAULT_CREDS |
                            SCH_CRED_IGNORE_NO_REVOCATION_CHECK | SCH_CRED_IGNORE_REVOCATION_OFFLINE;
        cred_data.grbitEnabledProtocols = SP_PROT_TLS1_2_CLIENT;
#ifdef SP_PROT_TLS1_3_CLIENT
        cred_data.grbitEnabledProtocols |= SP_PROT_TLS1_3_CLIENT;
#endif
        if (AcquireCredentialsHandleW(nullptr, const_cast<wchar_t*>(UNISP_NAME_W), SECPKG_CRED_OUTBOUND,
                                      nullptr, &cred_data, nullptr, nullptr, &cred, nullptr) != SEC_E_OK)
            failed("tls credentials were not acquired");
        have_cred = true;
        const DWORD request = ISC_REQ_SEQUENCE_DETECT | ISC_REQ_REPLAY_DETECT | ISC_REQ_CONFIDENTIALITY |
                              ISC_REQ_ALLOCATE_MEMORY | ISC_REQ_STREAM | ISC_REQ_USE_SUPPLIED_CREDS;
        DWORD attrs = 0;
        SECURITY_STATUS status = SEC_I_CONTINUE_NEEDED;
        bool first = true;
        while (status == SEC_I_CONTINUE_NEEDED || status == SEC_E_INCOMPLETE_MESSAGE) {
            SecBuffer out{};
            out.BufferType = SECBUFFER_TOKEN;
            SecBufferDesc out_desc{SECBUFFER_VERSION, 1, &out};
            if (first) {
                status = InitializeSecurityContextW(&cred, nullptr, const_cast<wchar_t*>(host_wide.c_str()),
                                                    request, 0, 0, nullptr, 0, &ctx, &out_desc, &attrs, nullptr);
                if (status == SEC_I_CONTINUE_NEEDED || status == SEC_E_OK) have_ctx = true;
                first = false;
            } else {
                if (encrypted.empty() || status == SEC_E_INCOMPLETE_MESSAGE) {
                    if (!wait_read(sock, 10000)) failed("tls handshake timed out");
                    char tmp[4096];
                    const int got = ::recv(sock, tmp, sizeof(tmp), 0);
                    if (got <= 0) failed("tls handshake failed");
                    encrypted.insert(encrypted.end(), tmp, tmp + got);
                }
                SecBuffer input[2]{};
                input[0].cbBuffer = static_cast<unsigned>(encrypted.size());
                input[0].BufferType = SECBUFFER_TOKEN;
                input[0].pvBuffer = encrypted.data();
                input[1].BufferType = SECBUFFER_EMPTY;
                SecBufferDesc in_desc{SECBUFFER_VERSION, 2, input};
                status = InitializeSecurityContextW(&cred, &ctx, const_cast<wchar_t*>(host_wide.c_str()), request,
                                                    0, 0, &in_desc, 0, nullptr, &out_desc, &attrs, nullptr);
                if (status == SEC_E_INCOMPLETE_MESSAGE) continue;
                if (input[1].BufferType == SECBUFFER_EXTRA && input[1].cbBuffer > 0 &&
                    input[1].cbBuffer <= encrypted.size()) {
                    encrypted.erase(encrypted.begin(), encrypted.end() - input[1].cbBuffer);
                } else {
                    encrypted.clear();
                }
            }
            if (out.cbBuffer && out.pvBuffer) {
                send_all(sock, static_cast<const char*>(out.pvBuffer), out.cbBuffer);
                FreeContextBuffer(out.pvBuffer);
            }
            if (status == SEC_E_OK || status == SEC_I_CONTINUE_NEEDED) continue;
            if (status != SEC_E_INCOMPLETE_MESSAGE) failed("tls handshake failed");
        }
        if (status != SEC_E_OK) failed("tls handshake failed");
        PCCERT_CONTEXT cert = nullptr;
        if (QueryContextAttributesW(&ctx, SECPKG_ATTR_REMOTE_CERT_CONTEXT, &cert) != SEC_E_OK || !cert)
            failed("tls peer certificate is missing");
        struct CertGuard {
            PCCERT_CONTEXT cert;
            ~CertGuard() { if (cert) CertFreeCertificateContext(cert); }
        } cert_guard{cert};
        verify_server(cert, host_wide);
        if (QueryContextAttributesW(&ctx, SECPKG_ATTR_STREAM_SIZES, &sizes) != SEC_E_OK)
            failed("tls stream sizes are unavailable");
        sizes_ready = true;
    }

    void encrypt_send(std::string_view payload) {
        if (!sizes_ready || sizes.cbMaximumMessage == 0 || sizes.cbMaximumMessage > 1024u * 1024u)
            failed("tls stream sizes are unavailable");
        const auto pieces = tls_record_pieces(payload.size(), sizes.cbMaximumMessage);
        std::size_t offset = 0;
        for (const auto piece : pieces) {
            const std::size_t total = static_cast<std::size_t>(sizes.cbHeader) + piece + sizes.cbTrailer;
            std::vector<char> message(total);
            std::memcpy(message.data() + sizes.cbHeader, payload.data() + offset, piece);
            SecBuffer buffers[4]{};
            buffers[0] = {sizes.cbHeader, SECBUFFER_STREAM_HEADER, message.data()};
            buffers[1] = {static_cast<unsigned>(piece), SECBUFFER_DATA, message.data() + sizes.cbHeader};
            buffers[2] = {sizes.cbTrailer, SECBUFFER_STREAM_TRAILER,
                          message.data() + sizes.cbHeader + piece};
            buffers[3] = {0, SECBUFFER_EMPTY, nullptr};
            SecBufferDesc desc{SECBUFFER_VERSION, 4, buffers};
            if (EncryptMessage(&ctx, 0, &desc, 0) != SEC_E_OK) failed("tls send failed");
            const std::size_t used = buffers[0].cbBuffer + buffers[1].cbBuffer + buffers[2].cbBuffer;
            if (used == 0 || used > total) failed("tls send failed");
            send_all(sock, message.data(), used);
            offset += piece;
        }
    }

    bool decrypt_available() {
        if (encrypted.empty()) return false;
        SecBuffer buffers[4]{};
        buffers[0] = {static_cast<unsigned>(encrypted.size()), SECBUFFER_DATA, encrypted.data()};
        buffers[1].BufferType = SECBUFFER_EMPTY;
        buffers[2].BufferType = SECBUFFER_EMPTY;
        buffers[3].BufferType = SECBUFFER_EMPTY;
        SecBufferDesc desc{SECBUFFER_VERSION, 4, buffers};
        const auto status = DecryptMessage(&ctx, &desc, 0, nullptr);
        if (status == SEC_E_INCOMPLETE_MESSAGE) return false;
        if (status == SEC_I_RENEGOTIATE) failed("tls renegotiation refused");
        if (status != SEC_E_OK) failed("tls receive failed");
        std::string extra;
        for (const auto& buffer : buffers) {
            if (buffer.BufferType == SECBUFFER_DATA && buffer.pvBuffer && buffer.cbBuffer)
                plain.append(static_cast<const char*>(buffer.pvBuffer), buffer.cbBuffer);
            else if (buffer.BufferType == SECBUFFER_EXTRA && buffer.pvBuffer && buffer.cbBuffer)
                extra.assign(static_cast<const char*>(buffer.pvBuffer), buffer.cbBuffer);
        }
        encrypted.assign(extra.begin(), extra.end());
        return true;
    }
#endif

    void connect() {
        close();
        if (config.host.empty() || config.port <= 0 || config.port > 65535) failed("pool endpoint is incomplete");
#ifdef _WIN32
        tcp_connect();
        if (config.tls) {
            tls = true;
            handshake();
        }
#else
        if (config.tls)
            failed("TLS is not linked in this build; refusing to skip certificate verification");
        addrinfo hints{};
        hints.ai_socktype = SOCK_STREAM;
        hints.ai_family = AF_UNSPEC;
        hints.ai_protocol = IPPROTO_TCP;
        addrinfo* result = nullptr;
        const auto port = std::to_string(config.port);
        if (getaddrinfo(config.host.c_str(), port.c_str(), &hints, &result) != 0)
            failed("pool name did not resolve");
        struct Guard {
            addrinfo* p;
            ~Guard() { if (p) freeaddrinfo(p); }
        } guard{result};
        int opened = -1;
        for (auto* it = result; it; it = it->ai_next) {
            opened = ::socket(it->ai_family, it->ai_socktype, it->ai_protocol);
            if (opened < 0) continue;
            if (::connect(opened, it->ai_addr, it->ai_addrlen) == 0) break;
            ::close(opened);
            opened = -1;
        }
        if (opened < 0) failed("pool connection failed");
        const int one = 1;
        ::setsockopt(opened, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
        fd = opened;
#endif
    }

    void send_line(std::string_view line) {
#ifdef _WIN32
        if (sock == INVALID_SOCKET) failed("pool connection lost");
#else
        if (fd < 0) failed("pool connection lost");
#endif
        std::string payload(line);
        if (payload.empty() || payload.back() != '\n') payload.push_back('\n');
        // Authorize is small. A share may carry one proof above the inbound cap.
        if (payload.size() > max_outbound_share_bytes) failed("outbound share exceeds the proof bound");
#ifdef _WIN32
        if (tls) encrypt_send(payload);
        else send_all(sock, payload.data(), payload.size());
#else
        send_all(fd, payload.data(), payload.size());
#endif
    }

    std::optional<std::string> recv_line(int timeout_ms) {
        if (auto existing = take_line(plain)) return existing;
#ifdef _WIN32
        if (sock == INVALID_SOCKET) failed("pool connection lost");
        if (tls && decrypt_available()) {
            if (auto line = take_line(plain)) return line;
        }
        if (!wait_read(sock, timeout_ms < 0 ? 0 : timeout_ms)) return std::nullopt;
        char tmp[4096];
        const int got = ::recv(sock, tmp, sizeof(tmp), 0);
        if (got <= 0) failed("pool connection lost");
        if (tls) {
            encrypted.insert(encrypted.end(), tmp, tmp + got);
            while (decrypt_available()) {
                if (auto line = take_line(plain)) return line;
            }
            return std::nullopt;
        }
        plain.append(tmp, tmp + got);
#else
        if (fd < 0) failed("pool connection lost");
        pollfd pfd{};
        pfd.fd = fd;
        pfd.events = POLLIN;
        const int ready = ::poll(&pfd, 1, timeout_ms);
        if (ready == 0) return std::nullopt;
        if (ready < 0) {
            if (errno == EINTR) return std::nullopt;
            failed("pool connection lost");
        }
        char tmp[4096];
        const auto got = ::recv(fd, tmp, sizeof(tmp), 0);
        if (got <= 0) failed("pool connection lost");
        plain.append(tmp, tmp + got);
#endif
        if (auto line = take_line(plain)) return line;
        return std::nullopt;
    }
};

PoolSession::PoolSession(SessionConfig config) : impl_(std::make_unique<Impl>(std::move(config))) {}
PoolSession::~PoolSession() = default;
void PoolSession::connect() { impl_->connect(); }
void PoolSession::close() noexcept { impl_->close(); }
void PoolSession::send_line(std::string_view line) { impl_->send_line(line); }
std::optional<std::string> PoolSession::recv_line(int timeout_ms) { return impl_->recv_line(timeout_ms); }
bool PoolSession::tls_linked() noexcept {
#ifdef _WIN32
    return true;
#else
    return false;
#endif
}

} // namespace neuro::wire
