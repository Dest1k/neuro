// SPDX-License-Identifier: MIT
#include "neuro/pool_session.hpp"
#include "neuro/pool_wire.hpp"

#include <chrono>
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
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
#ifdef NEURO_OPENSSL
#include <arpa/inet.h>
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#endif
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
    if (chain->TrustStatus.dwErrorStatus != CERT_TRUST_NO_ERROR)
        failed("tls certificate is not trusted");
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
    if (status.dwError != ERROR_SUCCESS) failed("tls hostname check failed");
}
using Socket = SOCKET;
constexpr Socket invalid_socket = INVALID_SOCKET;
void close_socket(Socket fd) { ::closesocket(fd); }
bool set_nonblocking(Socket fd) {
    u_long enabled = 1;
    return ::ioctlsocket(fd, FIONBIO, &enabled) == 0;
}
bool would_block() {
    const auto error = WSAGetLastError();
    return error == WSAEWOULDBLOCK || error == WSAEINPROGRESS || error == WSAEINTR;
}
#else
using Socket = int;
constexpr Socket invalid_socket = -1;
void close_socket(Socket fd) { ::close(fd); }
bool set_nonblocking(Socket fd) {
    const int flags = ::fcntl(fd, F_GETFL);
    return flags >= 0 && ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0;
}
bool would_block() {
    return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINPROGRESS || errno == EINTR;
}

#ifdef NEURO_OPENSSL
// A socket BIO would use write(2) and could terminate the whole process with
// SIGPIPE on a disconnected pool. Keep signal dispositions local to the caller
// by using the same MSG_NOSIGNAL policy as the plain transport.
BIO* tls_io(Socket& fd) {
    static const auto method = [] {
        std::unique_ptr<BIO_METHOD, decltype(&BIO_meth_free)> m(
            BIO_meth_new(BIO_get_new_index() | BIO_TYPE_SOURCE_SINK, "neuro pool socket"), BIO_meth_free);
        if (!m || !BIO_meth_set_write(m.get(), [](BIO* b, const char* data, int length) {
                BIO_clear_retry_flags(b);
                const int result = ::send(*static_cast<Socket*>(BIO_get_data(b)), data, length, MSG_NOSIGNAL);
                if (result < 0 && would_block()) BIO_set_retry_write(b);
                return result;
            }) || !BIO_meth_set_read(m.get(), [](BIO* b, char* data, int length) {
                BIO_clear_retry_flags(b);
                const int result = ::recv(*static_cast<Socket*>(BIO_get_data(b)), data, length, 0);
                if (result < 0 && would_block()) BIO_set_retry_read(b);
                return result;
            }) || !BIO_meth_set_ctrl(m.get(), [](BIO*, int cmd, long, void*) {
                return cmd == BIO_CTRL_FLUSH ? 1L : 0L;
            })) failed("tls socket method failed");
        return m;
    }();
    BIO* io = BIO_new(method.get());
    if (!io) failed("tls socket allocation failed");
    BIO_set_data(io, &fd);
    BIO_set_init(io, 1);
    return io;
}

void check_identity(SSL* ssl, const std::string& host) {
    unsigned char address[16];
    if (::inet_pton(AF_INET, host.c_str(), address) == 1 ||
        ::inet_pton(AF_INET6, host.c_str(), address) == 1) {
        if (!X509_VERIFY_PARAM_set1_ip_asc(SSL_get0_param(ssl), host.c_str()))
            failed("tls IP identity failed");
        return; // SNI contains a DNS name only.
    }
    // A leading dot has special subdomain-match semantics in OpenSSL.
    auto name = host;
    if (name.back() == '.') name.pop_back();
    if (name.empty() || name.front() == '.' || name.back() == '.' ||
        name.find("..") != std::string::npos ||
        name.find_first_not_of("0123456789.") == std::string::npos ||
        name.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-") !=
            std::string::npos)
        failed("invalid tls server name");
    SSL_set_hostflags(ssl, X509_CHECK_FLAG_NO_PARTIAL_WILDCARDS | X509_CHECK_FLAG_NEVER_CHECK_SUBJECT);
    if (SSL_set1_host(ssl, name.c_str()) != 1 || SSL_set_tlsext_host_name(ssl, name.c_str()) != 1)
        failed("tls server identity failed");
}
#endif
#endif

using Clock = std::chrono::steady_clock;
using Deadline = Clock::time_point;
using namespace std::chrono_literals;

// One absolute deadline for the entire operation, including short writes and
// fragmented handshake records. A zero-timeout receive still polls once.
bool ready(Socket fd, bool writing, Deadline until) {
    for (;;) {
        const auto left = std::chrono::ceil<std::chrono::milliseconds>(until - Clock::now());
        const int ms = left.count() > 0 ? static_cast<int>(left.count()) : 0;
#ifdef _WIN32
        fd_set io, errors;
        FD_ZERO(&io);
        FD_ZERO(&errors);
        FD_SET(fd, &io);
        FD_SET(fd, &errors);
        timeval tv{ms / 1000, (ms % 1000) * 1000};
        const auto result = ::select(0, writing ? nullptr : &io, writing ? &io : nullptr, &errors, &tv);
        if (result == SOCKET_ERROR && WSAGetLastError() == WSAEINTR) continue;
#else
        pollfd io{fd, static_cast<short>(writing ? POLLOUT : POLLIN), 0};
        const auto result = ::poll(&io, 1, ms);
        if (result < 0 && errno == EINTR) {
            if (Clock::now() >= until) return false;
            continue;
        }
#endif
        if (result < 0) failed("pool socket wait failed");
        return result > 0;
    }
}

// Owned by the session, not a connection. The compute thread can signal
// while the network thread is reconnecting without touching a socket, TLS
// object or replaceable handle. A signal is a hint to recheck the queue.
class ReceiveWake {
#ifdef _WIN32
    WSAEVENT network_ = WSA_INVALID_EVENT;
    HANDLE queued_ = nullptr;
#else
    int pipe_[2]{-1, -1};
#endif
public:
    ReceiveWake() {
#ifdef _WIN32
        (void)wsa();
        network_ = WSACreateEvent();
        if (network_ == WSA_INVALID_EVENT) failed("pool read event allocation failed");
        queued_ = CreateEventW(nullptr, FALSE, FALSE, nullptr); // auto reset
        if (!queued_) {
            WSACloseEvent(network_);
            failed("pool queue event allocation failed");
        }
#else
#ifdef __linux__
        if (::pipe2(pipe_, O_CLOEXEC | O_NONBLOCK) != 0) failed("pool wake pipe failed");
#else
        if (::pipe(pipe_) != 0) failed("pool wake pipe failed");
        for (auto fd : pipe_) {
            if (!set_nonblocking(fd) || ::fcntl(fd, F_SETFD, FD_CLOEXEC) < 0) {
                ::close(pipe_[0]);
                ::close(pipe_[1]);
                failed("pool wake pipe setup failed");
            }
        }
#endif
#endif
    }

    ~ReceiveWake() {
#ifdef _WIN32
        CloseHandle(queued_);
        WSACloseEvent(network_);
#else
        ::close(pipe_[0]);
        ::close(pipe_[1]);
#endif
    }
    ReceiveWake(const ReceiveWake&) = delete;
    ReceiveWake& operator=(const ReceiveWake&) = delete;

#ifdef _WIN32
    void attach(Socket sock) {
        if (!WSAResetEvent(network_) ||
            WSAEventSelect(sock, network_, FD_READ | FD_CLOSE) == SOCKET_ERROR)
            failed("pool read notification setup failed");
    }
#endif

    void signal() const noexcept {
#ifdef _WIN32
        SetEvent(queued_);
#else
        // A full pipe already has a pending wake. Never block the producer.
        const char byte = 1;
        while (::write(pipe_[1], &byte, 1) < 0 && errno == EINTR) {}
#endif
    }

    bool readable(Socket sock, Deadline until) const {
        for (;;) {
            const auto left = std::chrono::ceil<std::chrono::milliseconds>(until - Clock::now());
            const int ms = left.count() > 0 ? static_cast<int>(left.count()) : 0;
#ifdef _WIN32
            // The first ready handle wins. Leave the local wake pending if
            // only a fragment arrived, so the next wait cannot sleep on it.
            HANDLE events[]{network_, queued_};
            const DWORD result = WaitForMultipleObjects(2, events, FALSE, static_cast<DWORD>(ms));
            if (result == WAIT_TIMEOUT || result == WAIT_OBJECT_0 + 1) return false;
            if (result != WAIT_OBJECT_0) failed("pool read wait failed");
            WSANETWORKEVENTS changes{};
            if (WSAEnumNetworkEvents(sock, network_, &changes) == SOCKET_ERROR)
                failed("pool read event failed");
            return true;
#else
            pollfd io[]{{sock, POLLIN, 0}, {pipe_[0], POLLIN, 0}};
            const auto result = ::poll(io, 2, ms);
            if (result < 0 && errno == EINTR) {
                if (Clock::now() >= until) return false;
                continue;
            }
            if (result < 0) failed("pool read wait failed");
            if (io[0].revents) return true;
            if (io[1].revents) {
                char bytes[256];
                while (::read(pipe_[0], bytes, sizeof(bytes)) < 0 && errno == EINTR) {}
            }
            return false;
#endif
        }
    }
};

Socket open_socket(const SessionConfig& config, Deadline until) {
#ifdef _WIN32
    (void)wsa();
#endif
    addrinfo hints{};
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_family = AF_UNSPEC;
    hints.ai_protocol = IPPROTO_TCP;
    addrinfo* result = nullptr;
    const auto port = std::to_string(config.port);
    if (::getaddrinfo(config.host.c_str(), port.c_str(), &hints, &result) != 0)
        failed("pool name did not resolve");
    struct Guard {
        addrinfo* p;
        ~Guard() { if (p) ::freeaddrinfo(p); }
    } guard{result};
    for (auto* it = result; it; it = it->ai_next) {
        if (Clock::now() >= until) failed("pool connect timed out");
        struct Candidate {
            Socket fd;
            ~Candidate() { if (fd != invalid_socket) close_socket(fd); }
        } candidate{::socket(it->ai_family, it->ai_socktype, it->ai_protocol)};
        const auto fd = candidate.fd;
        if (fd == invalid_socket || !set_nonblocking(fd)) continue;
        if (::connect(fd, it->ai_addr, static_cast<int>(it->ai_addrlen)) != 0) {
            if (!would_block()) continue;
            const auto deadline = it->ai_next ? std::min(until, Clock::now() + 3s) : until;
            if (!ready(fd, true, deadline)) continue;
            int error = 0;
#ifdef _WIN32
            int length = sizeof(error);
#else
            socklen_t length = sizeof(error);
#endif
            if (::getsockopt(fd, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&error), &length) != 0 ||
                error != 0) continue;
        }
        const int one = 1;
        ::setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&one), sizeof(one));
        ::setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, reinterpret_cast<const char*>(&one), sizeof(one));
        candidate.fd = invalid_socket;
        return fd;
    }
    failed(Clock::now() >= until ? "pool connect timed out" : "pool connection failed");
}

void send_all(Socket fd, const char* data, std::size_t size, Deadline until) {
    while (size) {
        if (Clock::now() >= until) failed("pool send timed out");
#ifdef _WIN32
        const int wrote = ::send(fd, data, static_cast<int>(size), 0);
#else
        const auto wrote = ::send(fd, data, size, MSG_NOSIGNAL);
#endif
        if (wrote < 0 && would_block()) {
            if (!ready(fd, true, until)) failed("pool send timed out");
            continue;
        }
        if (wrote <= 0) failed("pool connection lost");
        data += wrote;
        size -= static_cast<std::size_t>(wrote);
    }
}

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
    ReceiveWake wake;
    std::string plain;
    Socket sock = invalid_socket;
#ifdef _WIN32
    bool tls = false;
    CredHandle cred{};
    CtxtHandle ctx{};
    bool have_cred = false;
    bool have_ctx = false;
    bool sizes_ready = false;
    SecPkgContext_StreamSizes sizes{};
    std::vector<char> encrypted;
    std::wstring host_wide;
#elif defined(NEURO_OPENSSL)
    std::unique_ptr<SSL, decltype(&SSL_free)> ssl{nullptr, SSL_free};
    char tls_input[16384];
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
        tls = false;
#elif defined(NEURO_OPENSSL)
        ssl.reset();
#endif
        if (sock != invalid_socket) {
            close_socket(sock);
            sock = invalid_socket;
        }
        plain.clear();
    }

#ifdef _WIN32
    void handshake(Deadline until) {
        host_wide = wide_host(config.host);
        SCHANNEL_CRED cred_data{};
        cred_data.dwVersion = SCHANNEL_CRED_VERSION;
        cred_data.dwFlags = SCH_CRED_AUTO_CRED_VALIDATION | SCH_CRED_NO_DEFAULT_CREDS |
                            SCH_CRED_REVOCATION_CHECK_CHAIN_EXCLUDE_ROOT | SCH_USE_STRONG_CRYPTO;
        // SCHANNEL_CRED is the legacy API. The target pool supports TLS 1.2.
        // Do not request TLS 1.3 without a SCH_CREDENTIALS post-handshake path.
        cred_data.grbitEnabledProtocols = SP_PROT_TLS1_2_CLIENT;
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
            if (Clock::now() >= until) failed("tls handshake timed out");
            SecBuffer out{};
            struct OutputGuard {
                SecBuffer& buffer;
                ~OutputGuard() { if (buffer.pvBuffer) FreeContextBuffer(buffer.pvBuffer); }
            } output_guard{out};
            out.BufferType = SECBUFFER_TOKEN;
            SecBufferDesc out_desc{SECBUFFER_VERSION, 1, &out};
            if (first) {
                status = InitializeSecurityContextW(&cred, nullptr, const_cast<wchar_t*>(host_wide.c_str()),
                                                    request, 0, 0, nullptr, 0, &ctx, &out_desc, &attrs, nullptr);
                if (status == SEC_I_CONTINUE_NEEDED || status == SEC_E_OK) have_ctx = true;
                first = false;
            } else {
                if (encrypted.empty() || status == SEC_E_INCOMPLETE_MESSAGE) {
                    if (!ready(sock, false, until)) failed("tls handshake timed out");
                    char tmp[4096];
                    const int got = ::recv(sock, tmp, sizeof(tmp), 0);
                    if (got < 0 && would_block()) continue;
                    if (got <= 0) failed("tls handshake failed");
                    if (encrypted.size() + got > 256u * 1024u) failed("tls handshake exceeds buffer");
                    encrypted.insert(encrypted.end(), tmp, tmp + got);
                }
                SecBuffer input[2]{};
                input[0].cbBuffer = static_cast<unsigned>(encrypted.size());
                input[0].BufferType = SECBUFFER_TOKEN;
                input[0].pvBuffer = encrypted.data();
                input[1].BufferType = SECBUFFER_EMPTY;
                SecBufferDesc in_desc{SECBUFFER_VERSION, 2, input};
                status = InitializeSecurityContextW(&cred, &ctx, const_cast<wchar_t*>(host_wide.c_str()), request,
                                                    0, 0, &in_desc, 0, &ctx, &out_desc, &attrs, nullptr);
                if (status == SEC_E_INCOMPLETE_MESSAGE) continue;
                if (input[1].BufferType == SECBUFFER_EXTRA && input[1].cbBuffer > 0 &&
                    input[1].cbBuffer <= encrypted.size()) {
                    encrypted.erase(encrypted.begin(), encrypted.end() - input[1].cbBuffer);
                } else {
                    encrypted.clear();
                }
            }
            if (out.cbBuffer && out.pvBuffer) {
                send_all(sock, static_cast<const char*>(out.pvBuffer), out.cbBuffer, until);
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
        if (Clock::now() >= until) failed("tls handshake timed out");
        sizes_ready = true;
    }

    void encrypt_send(std::string_view payload, Deadline until) {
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
            send_all(sock, message.data(), used, until);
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
        std::size_t extra = 0;
        for (const auto& buffer : buffers) {
            if (buffer.BufferType == SECBUFFER_DATA && buffer.pvBuffer && buffer.cbBuffer)
                plain.append(static_cast<const char*>(buffer.pvBuffer), buffer.cbBuffer);
            else if (buffer.BufferType == SECBUFFER_EXTRA)
                extra = buffer.cbBuffer;
        }
        // Schannel reports a count of trailing bytes. Preserve the tail even
        // if the provider does not populate pvBuffer for SECBUFFER_EXTRA.
        if (extra >= encrypted.size()) failed("tls receive made no progress");
        encrypted.erase(encrypted.begin(), encrypted.end() - extra);
        return true;
    }
#elif defined(NEURO_OPENSSL)
    // Call before any other OpenSSL operation on the same thread. A read
    // can require writing to the wire, and a write can require reading.
    bool wait_tls(int result, Deadline until, bool receiving = false) {
        const auto error = SSL_get_error(ssl.get(), result);
        if (error != SSL_ERROR_WANT_READ && error != SSL_ERROR_WANT_WRITE) {
            if (SSL_get_verify_result(ssl.get()) != X509_V_OK)
                failed("tls certificate chain or server name rejected");
            failed("tls protocol failure or connection lost");
        }
        if (Clock::now() >= until) return false;
        if (receiving && error == SSL_ERROR_WANT_READ) return wake.readable(sock, until);
        return ready(sock, error == SSL_ERROR_WANT_WRITE, until);
    }

    void handshake(Deadline until) {
        ERR_clear_error();
        std::unique_ptr<SSL_CTX, decltype(&SSL_CTX_free)> ctx(SSL_CTX_new(TLS_client_method()), SSL_CTX_free);
        if (!ctx || SSL_CTX_set_min_proto_version(ctx.get(), TLS1_2_VERSION) != 1 ||
            SSL_CTX_set_default_verify_paths(ctx.get()) != 1)
            failed("tls client initialization failed");
        SSL_CTX_set_verify(ctx.get(), SSL_VERIFY_PEER, nullptr);
        SSL_CTX_set_options(ctx.get(), SSL_OP_NO_RENEGOTIATION | SSL_OP_NO_COMPRESSION);
        SSL_CTX_set_mode(ctx.get(), SSL_MODE_ENABLE_PARTIAL_WRITE);
        ssl.reset(SSL_new(ctx.get()));
        if (!ssl) failed("tls client allocation failed");
        check_identity(ssl.get(), config.host);
        auto* io = tls_io(sock);
        SSL_set_bio(ssl.get(), io, io);
        for (;;) {
            if (Clock::now() >= until) failed("tls handshake timed out");
            ERR_clear_error();
            const auto result = SSL_connect(ssl.get());
            if (result == 1) break;
            if (!wait_tls(result, until)) failed("tls handshake timed out");
        }
        std::unique_ptr<X509, decltype(&X509_free)> peer(SSL_get_peer_certificate(ssl.get()), X509_free);
        if (!peer || SSL_get_verify_result(ssl.get()) != X509_V_OK) failed("tls peer verification failed");
        if (Clock::now() >= until) failed("tls handshake timed out");
    }

    void encrypt_send(std::string_view payload, Deadline until) {
        while (!payload.empty()) {
            if (Clock::now() >= until) failed("tls send timed out");
            std::size_t written = 0;
            ERR_clear_error();
            const auto result = SSL_write_ex(ssl.get(), payload.data(), payload.size(), &written);
            if (result == 1) {
                if (!written || written > payload.size()) failed("invalid tls send length");
                payload.remove_prefix(written);
            } else if (!wait_tls(result, until)) {
                failed("tls send timed out");
            }
        }
    }

    std::optional<std::string> receive_tls(Deadline until) {
        for (;;) {
            if (auto line = take_line(plain)) return line;
            // Read buffered plaintext first, including on zero-timeout polls.
            std::size_t count = 0;
            ERR_clear_error();
            const auto result = SSL_read_ex(ssl.get(), tls_input, sizeof(tls_input), &count);
            if (result == 1) {
                if (!count) failed("empty tls read");
                plain.append(tls_input, count);
                if (Clock::now() >= until) return take_line(plain);
            } else if (!wait_tls(result, until, true)) {
                return std::nullopt;
            }
        }
    }
#endif

    void connect() {
        close();
        if (config.host.empty() || config.host.size() > 253 || config.host.find('\0') != std::string::npos ||
            config.port <= 0 || config.port > 65535) failed("pool endpoint is incomplete");
#if !defined(_WIN32) && !defined(NEURO_OPENSSL)
        if (config.tls)
            failed("TLS is not linked in this build; refusing to skip certificate verification");
#endif
        const auto deadline = Clock::now() + 10s;
        sock = open_socket(config, deadline);
#ifdef _WIN32
        if (config.tls) {
            tls = true;
            handshake(deadline);
        }
        wake.attach(sock);
#elif defined(NEURO_OPENSSL)
        if (config.tls) handshake(deadline);
#endif
    }

    void send_line(std::string_view line) {
        if (sock == invalid_socket) failed("pool connection lost");
        const auto deadline = Clock::now() + 5s;
        std::string payload(line);
        if (payload.empty() || payload.back() != '\n') payload.push_back('\n');
        if (payload.size() > max_outbound_share_bytes) failed("outbound share exceeds the proof bound");
#ifdef _WIN32
        if (tls) return encrypt_send(payload, deadline);
#elif defined(NEURO_OPENSSL)
        if (config.tls) return encrypt_send(payload, deadline);
#endif
        send_all(sock, payload.data(), payload.size(), deadline);
    }

    std::optional<std::string> recv_line(int timeout_ms) {
        if (sock == invalid_socket) failed("pool connection lost");
        const auto deadline = Clock::now() + std::chrono::milliseconds(std::max(timeout_ms, 0));
#if defined(NEURO_OPENSSL) && !defined(_WIN32)
        if (config.tls) return receive_tls(deadline);
#endif
        bool polled = false;
        for (;;) {
            if (auto line = take_line(plain)) return line;
#ifdef _WIN32
            // A single read can contain an ACK, part of a notify and further
            // complete TLS records. Never wait for new traffic to finish them.
            if (tls && decrypt_available()) continue;
#endif
            if (polled && Clock::now() >= deadline) return std::nullopt;
            if (!wake.readable(sock, deadline)) return std::nullopt;
            polled = true;
            char tmp[16384];
            const auto got = ::recv(sock, tmp, sizeof(tmp), 0);
            if (got < 0 && would_block()) continue;
            if (got <= 0) failed("pool connection lost");
#ifdef _WIN32
            if (tls) {
                if (encrypted.size() + got > 64u * 1024u) failed("tls record exceeds buffer");
                encrypted.insert(encrypted.end(), tmp, tmp + got);
                continue;
            }
#endif
            plain.append(tmp, static_cast<std::size_t>(got));
        }
    }
};

PoolSession::PoolSession(SessionConfig config) : impl_(std::make_unique<Impl>(std::move(config))) {}
PoolSession::~PoolSession() = default;
void PoolSession::connect() {
    try { impl_->connect(); }
    catch (...) { close(); throw; }
}
void PoolSession::close() noexcept { impl_->close(); }
void PoolSession::send_line(std::string_view line) {
    try { impl_->send_line(line); }
    catch (...) { close(); throw; }
}
void PoolSession::wake_receive() noexcept { impl_->wake.signal(); }
std::optional<std::string> PoolSession::recv_line(int timeout_ms) {
    try { return impl_->recv_line(timeout_ms); }
    catch (...) { close(); throw; }
}
bool PoolSession::tls_linked() noexcept {
#if defined(_WIN32) || defined(NEURO_OPENSSL)
    return true;
#else
    return false;
#endif
}

} // namespace neuro::wire
