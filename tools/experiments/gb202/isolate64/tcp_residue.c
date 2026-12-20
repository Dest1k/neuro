/* Disposable Linux guest with -nic none and loopback already up.
 * No DNS, servers outside this process, routes, filters, or privilege needed.
 * Demonstrates TCP facts only. The admission decision is a synthetic fixture. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <inttypes.h>
#include <linux/sockios.h>
#include <linux/tcp.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "TCP_RESIDUE_FAIL line=%d errno=%d\n", __LINE__, errno); exit(1); } } while (0)
static const char header[] = "POST /sample HTTP/1.1\r\nHost: test.invalid\r\nContent-Length: 8\r\nExpect: 100-continue\r\n\r\n";
static const char interim[] = "HTTP/1.1 100 Continue\r\n\r\n";
static const char denied[] = "HTTP/1.1 503 Service Unavailable\r\nRetry-After: 3\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
static const char accepted[] = "HTTP/1.1 200 OK\r\nContent-Length: 131072\r\nConnection: close\r\n\r\n";
static unsigned char payload[131072];
static struct sockaddr_in local = {.sin_family=AF_INET};

static int open_peer(void) {
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0), size = 8192;
    CHECK(fd >= 0);
    CHECK(setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &size, sizeof size) == 0);
    CHECK(local.sin_addr.s_addr == htonl(INADDR_LOOPBACK) && local.sin_port);
    CHECK(connect(fd, (struct sockaddr *)&local, sizeof local) == 0);
    return fd;
}
static int take(int listener) {
    struct sockaddr_in sa;
    socklen_t len = sizeof sa;
    int fd = accept(listener, (struct sockaddr *)&sa, &len), size = 131072;
    CHECK(fd >= 0 && len == sizeof sa && sa.sin_addr.s_addr == htonl(INADDR_LOOPBACK));
    CHECK(setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &size, sizeof size) == 0);
    return fd;
}
static void put(int fd, const void *buf, size_t n) {
    const unsigned char *p = buf;
    while (n) {
        ssize_t z = send(fd, p, n, MSG_NOSIGNAL);
        CHECK(z > 0);
        p += z;
        n -= (size_t)z;
    }
}
static void verify(int fd, const void *expected, size_t n) {
    const unsigned char *p = expected;
    unsigned char buf[4096];
    while (n) {
        ssize_t z = read(fd, buf, n < sizeof buf ? n : sizeof buf);
        CHECK(z > 0 && !memcmp(buf, p, (size_t)z));
        p += z;
        n -= (size_t)z;
    }
}
static void eof(int fd) {
    char x;
    CHECK(read(fd, &x, 1) == 0);
}
static int queued(int fd, unsigned long op) {
    int n = -1;
    CHECK(ioctl(fd, op, &n) == 0 && n >= 0);
    return n;
}
static uint64_t ack(int fd) {
    struct tcp_info info = {0};
    socklen_t len = sizeof info;
    CHECK(getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &len) == 0);
    CHECK(len >= offsetof(struct tcp_info, tcpi_bytes_acked) + sizeof info.tcpi_bytes_acked);
    CHECK(info.tcpi_state == 1); /* Established on both samples. */
    return info.tcpi_bytes_acked;
}
static uint64_t flushed(int fd) {
    for (int i=0; i<2000; i++) {
        if (!queued(fd, SIOCOUTQ)) return ack(fd);
        usleep(1000);
    }
    CHECK(0);
    return 0;
}
static void refuse(int fd, int client) {
    put(fd, denied, sizeof denied - 1);
    CHECK(shutdown(fd, SHUT_WR) == 0);
    verify(client, denied, sizeof denied - 1);
    eof(client);
    close(client);
    close(fd);
}

int main(void) {
    alarm(20);
    for (size_t i=0; i<sizeof payload; ++i) payload[i] = (unsigned char)(i*31+17);
    int listener = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    CHECK(listener >= 0);
    local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    CHECK(bind(listener, (struct sockaddr *)&local, sizeof local) == 0);
    socklen_t len = sizeof local;
    CHECK(getsockname(listener, (struct sockaddr *)&local, &len) == 0);
    CHECK(listen(listener, 8) == 0);
    int ca = open_peer(), a = take(listener), cb = open_peer(), b = take(listener);
    int cq = open_peer(); /* established, waiting for accept */
    put(ca, header, sizeof header - 1);
    verify(a, header, sizeof header - 1);
    /* A has an accepted header. B has not sent a byte. Their passive queues
       and outgoing byte-ack counters are indistinguishable here. */
    CHECK(!queued(a, SIOCINQ) && !queued(b, SIOCINQ));
    uint64_t base = flushed(a);
    CHECK(base == flushed(b));
    put(a, interim, sizeof interim - 1);
    verify(ca, interim, sizeof interim - 1);
    uint64_t ack100 = flushed(a);
    CHECK(ack100 - base == sizeof interim - 1);
    put(ca, "abc", 3);
    verify(a, "abc", 3);
    /* Synthetic cut. Keep A. Refuse B, Q and a newly opened N. */
    int q = take(listener), cn = open_peer(), n = take(listener);
    int denied_clients[] = {cb, cq, cn}, denied_servers[] = {b, q, n};
    for (size_t i=0; i<3; ++i) {
        put(denied_clients[i], header, sizeof header - 1);
        verify(denied_servers[i], header, sizeof header - 1);
        refuse(denied_servers[i], denied_clients[i]);
    }
    put(ca, "defgh", 5);
    verify(a, "defgh", 5);
    put(a, accepted, sizeof accepted - 1);
    uint64_t ack200 = flushed(a); /* ca has not read the response headers. */
    CHECK(ack200 - ack100 == sizeof accepted - 1);
    CHECK(queued(ca, SIOCINQ) == (int)sizeof accepted - 1);
    put(a, payload, sizeof payload);
    int backlog = queued(a, SIOCOUTQ);
    CHECK(backlog > 0);
    verify(ca, accepted, sizeof accepted - 1);
    verify(ca, payload, sizeof payload);
    CHECK(flushed(a) - ack200 == sizeof payload);
    CHECK(shutdown(a, SHUT_WR) == 0);
    eof(ca);
    close(ca);
    close(a);
    close(listener);
    printf("TCP_RESIDUE_OK equal_initial=1 ack100=%" PRIu64 " ack200_unread=%" PRIu64
           " tx_pending=%d body=%zu matched=1 eof=1 refused=3\n",
           ack100-base, ack200-ack100, backlog, sizeof payload);
    return 0;
}
