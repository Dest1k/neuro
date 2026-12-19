/* CLOCKRECV16. This is an offline unit harness. Only the pinned receiver functions
 * are inserted by verify_receiver.py. No clock, socket, event loop or bus I/O. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <math.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/timex.h>

#define OFFSET_1900_1970 2208988800ULL
#define TIME_EPOCH 1600000000U /* fixture dates are well after the build epoch */
#define USEC_PER_SEC 1000000ULL
#define NSEC_PER_SEC 1000000000LL
#define ELEMENTSOF(a) (sizeof(a)/sizeof((a)[0]))
#define ASSERT_PTR(a) (a)
#define NTP_FIELD_LEAP(x) ((x)>>6)
#define NTP_FIELD_VERSION(x) (((x)>>3)&7)
#define NTP_FIELD_MODE(x) ((x)&7)
#define NTP_LEAP_NOTINSYNC 3
#define NTP_LEAP_PLUSSEC 1
#define NTP_LEAP_MINUSSEC 2
#define NTP_MODE_SERVER 4
#define IN_SET(x,a,b) ((x)==(a)||(x)==(b))
#define SYNTHETIC_ERRNO(e) (-(e))
#define _cleanup_free_
#define CMSG_BUFFER_TYPE(size) union {char data[64]; long align;}
#define CMSG_FIND_AND_COPY_DATA(...) (stamp_known ? &arrival : NULL)
#define log_debug(...) ((void)0)
#define log_debug_errno(...) ((void)0)
#define log_warning(...) ((void)0)
#define log_warning_errno(...) ((void)0)
#define log_struct(...) ((void)0)
#define log_info(...) ((void)0)
#define log_error_errno(n,...) fake_error(n)
#define log2i(n) (63 - __builtin_clzll(n))
#define sd_event_source_unref(x) NULL
#define manager_listen_stop(m) ((void)0)
#define manager_connect(m) (-1)
#define manager_arm_timer(m,t) 0
#define manager_save_time_and_rearm(m,t) 0
#define sd_notifyf(...) 0
#define server_address_pretty(m,p) ((void)(p))
#define sd_bus_is_ready(bus) 1
#define sockaddr_equal(a,b) (peer_ok)
#define triple_timestamp_now(p) (*(p)=decision)
#define clock_adjtime(clock,tm) fake_adjust(tm)
#define touch(path) record('M')
#define sd_bus_emit_properties_changed(...) record('B')

struct ntp_ts { uint32_t sec,frac; };
struct ntp_ts_short { uint16_t sec,frac; };
struct ntp_msg {
    uint8_t field,stratum,poll,precision;
    struct ntp_ts_short root_delay,root_dispersion;
    uint32_t refid;
    struct ntp_ts reference,origin_time,recv_time,trans_time;
};
_Static_assert(sizeof(struct ntp_msg)==48, "fixture layout");
union sockaddr_union { struct sockaddr sa; };
typedef int sd_event_source;
typedef uint64_t usec_t;
typedef struct { usec_t realtime,monotonic,boottime; } triple_timestamp;
typedef struct {
    bool rtc_local_time,jumped,poll_resync,pending,spike,talking,synchronized;
    void *event_timeout,*current_server_name,*current_server_address;
    int64_t drift_freq;
    uint64_t packet_count,retry_interval,root_distance_max_usec,poll_interval_usec,poll_interval_min_usec,poll_interval_max_usec;
    unsigned missed_replies,samples_idx;
    double samples_jitter;
    struct { double delay,offset; } samples[8];
    struct ntp_ts request_nonce;
    struct timespec trans_time,trans_time_mon,origin_time,dest_time;
    struct ntp_msg ntpmsg;
} Manager;
static struct ntp_msg packet;
static struct timespec arrival;
static triple_timestamp decision;
static int stamp_known, peer_ok, fail, errors;
static char trace[8];
static int record(char mark) {
    size_t i=strlen(trace);
    assert(i+1<sizeof(trace));
    trace[i]=mark;
    return 0;
}
static int fake_error(int n) { errors++; return n; }
static int fake_adjust(const struct timex *tx) {
    assert(!!(tx->modes&ADJ_SETOFFSET) != !!(tx->modes&ADJ_OFFSET));
    record(tx->modes&ADJ_SETOFFSET ? 'J' : 'S');
    if(fail) { errno=EPERM; return -1; }
    return 0;
}
static ssize_t recvmsg_safe(int fd,struct msghdr *msg,int flags) {
    assert(fd==-1 && flags==MSG_DONTWAIT);
    memcpy(msg->msg_iov->iov_base,&packet,sizeof(packet));
    return sizeof(packet);
}

/* INSERT_PINNED_FUNCTIONS */

static struct timespec ts(uint64_t ns) {
    return (struct timespec){.tv_sec=ns/NSEC_PER_SEC,.tv_nsec=ns%NSEC_PER_SEC};
}
static struct ntp_ts wire(uint64_t x) {
    return (struct ntp_ts){htonl((uint32_t)(x>>32)), htonl((uint32_t)x)};
}
int main(void) {
    uint64_t a,x,y,d,now;
    int nonce_ok,pending;
    unsigned count,delay,disp;
    int rc;
    while ((rc=scanf("%"SCNu64" %"SCNu64" %"SCNu64" %"SCNu64" %"SCNu64
                     " %d %d %d %d %d %u %u %u",
                     &a,&x,&y,&d,&now,&stamp_known,&nonce_ok,&peer_ok,&pending,&fail,&count,&delay,&disp))==13) {
        memset(trace,0,sizeof(trace));
        errors=0;
        sd_event_source ev=1;
        Manager m={.pending=pending,.current_server_name=&ev,.current_server_address=&ev,
          .request_nonce=wire(91),.trans_time=ts(a),.trans_time_mon=ts(100*NSEC_PER_SEC),
          .packet_count=count,.poll_interval_usec=32*USEC_PER_SEC,
          .poll_interval_min_usec=32*USEC_PER_SEC,.poll_interval_max_usec=2048*USEC_PER_SEC,
          .root_distance_max_usec=NTP_ROOT_DISTANCE_MAX_USEC};
        packet=(struct ntp_msg){.field=36,.stratum=2,
          .origin_time=wire(nonce_ok?91:92),.recv_time=wire(x),.trans_time=wire(y),
          .root_delay={htons(delay>>16),htons(delay)},.root_dispersion={htons(disp>>16),htons(disp)}};
        arrival=ts(d);
        decision=(triple_timestamp){now/1000,(100*NSEC_PER_SEC+now-a)/1000,(100*NSEC_PER_SEC+now-a)/1000};
        int r=manager_receive_response(&ev,-1,EPOLLIN,&m);
        printf("%s %d %d %"PRIu64" %d %d\n",trace[0]?trace:"-",r,errors,m.packet_count,m.spike,m.synchronized);
    }
    return rc==EOF?0:1;
}
