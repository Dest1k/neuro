// SPDX-License-Identifier: MIT
// Real TLS over loopback. Ephemeral signing keys never leave this process.
#include "neuro/pool_session.hpp"

#include <arpa/inet.h>
#include <openssl/pem.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <unistd.h>

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <future>
#include <iostream>
#include <thread>

namespace {
using namespace std::chrono_literals;
using neuro::wire::PoolSession;
using Key = std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)>;
using Cert = std::unique_ptr<X509, decltype(&X509_free)>;
using Context = std::unique_ptr<SSL_CTX, decltype(&SSL_CTX_free)>;
using Stream = std::unique_ptr<SSL, decltype(&SSL_free)>;

void check(bool value, const char* message) {
    if (!value) throw std::runtime_error(message);
}

Key make_key() {
    std::unique_ptr<EVP_PKEY_CTX, decltype(&EVP_PKEY_CTX_free)> ctx(
        EVP_PKEY_CTX_new_id(EVP_PKEY_EC, nullptr), EVP_PKEY_CTX_free);
    EVP_PKEY* out = nullptr;
    check(ctx && EVP_PKEY_keygen_init(ctx.get()) == 1 &&
          EVP_PKEY_CTX_set_ec_paramgen_curve_nid(ctx.get(), NID_X9_62_prime256v1) == 1 &&
          EVP_PKEY_keygen(ctx.get(), &out) == 1, "key generation");
    return Key(out, EVP_PKEY_free);
}

Cert issue(EVP_PKEY* subject, X509* issuer, EVP_PKEY* signer, const char* san, int serial) {
    Cert cert(X509_new(), X509_free);
    check(cert && X509_set_version(cert.get(), 2) &&
          ASN1_INTEGER_set(X509_get_serialNumber(cert.get()), serial) &&
          X509_gmtime_adj(X509_getm_notBefore(cert.get()), -60) &&
          X509_gmtime_adj(X509_getm_notAfter(cert.get()), 3600) &&
          X509_set_pubkey(cert.get(), subject), "certificate fields");
    auto* name = X509_get_subject_name(cert.get());
    check(X509_NAME_add_entry_by_txt(name, "CN", MBSTRING_ASC,
             reinterpret_cast<const unsigned char*>(issuer ? "localhost" : "loopback test root"), -1, -1, 0) &&
          X509_set_issuer_name(cert.get(), issuer ? X509_get_subject_name(issuer) : name), "issuer");
    const auto extension = [&](int type, const char* text) {
        std::unique_ptr<X509_EXTENSION, decltype(&X509_EXTENSION_free)> value(
            X509V3_EXT_conf_nid(nullptr, nullptr, type, const_cast<char*>(text)), X509_EXTENSION_free);
        check(value && X509_add_ext(cert.get(), value.get(), -1), "certificate extension");
    };
    extension(NID_basic_constraints, issuer ? "critical,CA:FALSE" : "critical,CA:TRUE");
    extension(NID_key_usage, issuer ? "critical,digitalSignature" : "critical,keyCertSign,cRLSign");
    if (issuer) extension(NID_ext_key_usage, "serverAuth");
    if (san) extension(NID_subject_alt_name, san);
    check(X509_sign(cert.get(), signer, EVP_sha256()) > 0, "certificate signature");
    return cert;
}

struct Scratch {
    char dir[64] = "/tmp/neuro-loopback-ca-XXXXXX";
    Scratch() { check(mkdtemp(dir) != nullptr, "temporary CA directory"); }
    ~Scratch() { std::error_code ec; std::filesystem::remove_all(dir, ec); }
};

struct Socket {
    int fd;
    ~Socket() { if (fd >= 0) ::close(fd); }
};

template<class Peer, class Client>
void loopback(const std::string& host, Peer peer, Client client) {
    Socket listener{::socket(AF_INET, SOCK_STREAM, 0)};
    sockaddr_in local{};
    local.sin_family = AF_INET;
    local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    socklen_t len = sizeof(local);
    check(listener.fd >= 0 && !::bind(listener.fd, reinterpret_cast<sockaddr*>(&local), len) &&
          !::getsockname(listener.fd, reinterpret_cast<sockaddr*>(&local), &len) &&
          !::listen(listener.fd, 1), "loopback listener");
    auto server = std::async(std::launch::async, [&] {
        // Only the server uses OpenSSL's ordinary blocking socket BIO.
        sigset_t blocked;
        sigemptyset(&blocked);
        sigaddset(&blocked, SIGPIPE);
        check(!pthread_sigmask(SIG_BLOCK, &blocked, nullptr), "server signal mask");
        pollfd io{listener.fd, POLLIN, 0};
        check(::poll(&io, 1, 3000) == 1, "no incoming TLS connection");
        Socket accepted{::accept(listener.fd, nullptr, nullptr)};
        timeval limit{3, 0};
        check(accepted.fd >= 0 &&
              !::setsockopt(accepted.fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit)) &&
              !::setsockopt(accepted.fd, SOL_SOCKET, SO_SNDTIMEO, &limit, sizeof(limit)), "accept");
        peer(accepted.fd);
    });
    PoolSession session({host, ntohs(local.sin_port), true});
    client(session);
    session.close();
    server.get();
}

void exchange(SSL_CTX* ctx, const std::string& host, bool success) {
    const std::string proof(150000, 'p');
    loopback(host, [&](int fd) {
        Stream ssl(SSL_new(ctx), SSL_free);
        check(ssl && SSL_set_fd(ssl.get(), fd), "server setup");
        const int result = SSL_accept(ssl.get());
        if (!success) {
            check(result != 1, "untrusted handshake succeeded");
            return;
        }
        check(result == 1, "server handshake");
        const char* sni = SSL_get_servername(ssl.get(), TLSEXT_NAMETYPE_host_name);
        check(host == "localhost" ? sni && sni == host : sni == nullptr, "wrong DNS or IP SNI");
        const auto receive = [&](std::size_t length) {
            std::string data(length, '\0');
            for (std::size_t pos = 0; pos < length;) {
                std::size_t n = 0;
                check(SSL_read_ex(ssl.get(), data.data()+pos, length-pos, &n) && n, "server read");
                pos += n;
            }
            return data;
        };
        check(receive(proof.size()+1) == proof + "\n", "multi-record proof changed");
        check(SSL_write(ssl.get(), "partial", 7) == 7, "partial send");
        check(receive(5) == "more\n", "send after read timeout");
        const std::string reply = std::string(50000, 't') + "\r\nnext\n";
        check(SSL_write(ssl.get(), reply.data(), static_cast<int>(reply.size())) ==
              static_cast<int>(reply.size()), "multi-record response");
        check(receive(6) == "close\n", "send after buffered frame");
        SSL_shutdown(ssl.get());
    }, [&](PoolSession& session) {
        if (!success) {
            bool refused = false;
            try { session.connect(); }
            catch (const std::runtime_error&) { refused = true; }
            check(refused, "client accepted bad certificate");
            try { session.send_line("no plaintext"); }
            catch (const std::runtime_error&) { return; }
            check(false, "client socket survived failed handshake");
        }
        session.connect();
        // The outstanding wake belongs to the reader even across a multi-record write.
        session.wake_receive();
        session.send_line(proof);
        using Clock = std::chrono::steady_clock;
        const auto start = Clock::now();
        check(!session.recv_line(2000) && Clock::now() - start < 1s, "TLS lost wake before receive");
        const auto idle = Clock::now();
        check(!session.recv_line(60) && Clock::now() - idle >= 30ms,
              "consumed TLS wake kept receive ready or returned a fragment");
        auto signal = std::async(std::launch::async, [&session] {
            std::this_thread::sleep_for(40ms);
            const auto sent = Clock::now();
            session.wake_receive();
            return sent;
        });
        const auto line = session.recv_line(2000);
        const auto returned = Clock::now();
        const auto sent = signal.get();
        check(!line && sent <= returned && returned - sent < 1s, "TLS wake missed a waiting receive");
        session.send_line("more");
        check(session.recv_line(2500) == "partial" + std::string(50000, 't'), "fragment lost");
        session.wake_receive();
        check(session.recv_line(0) == "next", "TLS wake took priority over a buffered line");
        // The buffered read may have left the wake pending. Consume it before the EOF check.
        check(!session.recv_line(60), "unexpected extra TLS frame");
        session.send_line("close");
        try { (void)session.recv_line(2000); }
        catch (const std::runtime_error&) { return; }
        check(false, "TLS EOF reported as idle");
    });
}

void handshake_timeout() {
    loopback("127.0.0.1", [](int fd) {
        char hello[8192];
        check(::recv(fd, hello, sizeof(hello), 0) > 0 && hello[0] == 22, "missing ClientHello");
        timeval limit{13, 0};
        check(!::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, sizeof(limit)), "set TLS timeout");
        while (::recv(fd, hello, sizeof(hello), 0) > 0) {}
    }, [](PoolSession& session) {
        const auto start = std::chrono::steady_clock::now();
        try { session.connect(); }
        catch (const std::runtime_error& error) {
            const auto time = std::chrono::steady_clock::now() - start;
            check(time >= 9s && time < 12s && std::string(error.what()).find("timed out") != std::string::npos,
                  "TLS handshake deadline not enforced");
            return;
        }
        check(false, "silent TLS server accepted");
    });
}
} // namespace

int main() {
    try {
        check(PoolSession::tls_linked(), "TLS client missing");
        Scratch scratch;
        const auto root_path = std::string(scratch.dir) + "/ca.pem";
        const auto ca_key = make_key();
        const auto ca = issue(ca_key.get(), nullptr, ca_key.get(), nullptr, 1);
        {
            std::unique_ptr<BIO, decltype(&BIO_free)> file(BIO_new_file(root_path.c_str(), "w"), BIO_free);
            check(file && PEM_write_bio_X509(file.get(), ca.get()), "temporary CA");
        }
        check(!setenv("SSL_CERT_FILE", root_path.c_str(), 1) && !setenv("SSL_CERT_DIR", scratch.dir, 1),
              "set test trust anchors");
        const auto key = make_key();
        const auto dns = issue(key.get(), ca.get(), ca_key.get(), "DNS:localhost", 2);
        const auto ip = issue(key.get(), ca.get(), ca_key.get(), "IP:127.0.0.1", 3);
        Context ctx(SSL_CTX_new(TLS_server_method()), SSL_CTX_free);
        check(ctx && SSL_CTX_use_certificate(ctx.get(), dns.get()) &&
              SSL_CTX_use_PrivateKey(ctx.get(), key.get()), "test server context");
        exchange(ctx.get(), "localhost", true);
        exchange(ctx.get(), "127.0.0.1", false);
        check(SSL_CTX_use_certificate(ctx.get(), ip.get()) &&
              SSL_CTX_set_max_proto_version(ctx.get(), TLS1_2_VERSION), "set TLS 1.2 IP cert");
        exchange(ctx.get(), "127.0.0.1", true);
        exchange(ctx.get(), "localhost", false); // matching CN is insufficient
        check(!setenv("SSL_CERT_FILE", "/dev/null", 1), "clear trust");
        exchange(ctx.get(), "127.0.0.1", false);
        handshake_timeout();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
    std::cout << "pool TLS loopback checks passed\n";
}
