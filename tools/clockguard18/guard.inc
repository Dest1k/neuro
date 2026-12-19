/* Synthetic receiver only. No transport, persistence, real timers or kernel effect.
 * The caller supplies immutable observations, including an independently verified
 * worst-case bound through completion. Missing evidence always closes the gate. */
typedef __int128 Wide;
enum { MS=1000000, SEC=1000000000, LIFE=1300*MS };
typedef struct { int64_t real, mono, boot; } Stamp;
typedef struct { uint64_t window, guest, service, left, right, source, epoch; } Binding;
typedef struct {
    Binding id;
    Stamp at;
    bool left_verified, right_verified, continuous;
} Witness;
typedef struct {
    Witness barrier, sent, receive, final;
    int64_t first_restriction, cutoff_boot, return_reserve; /* BOOTTIME ns */
    bool return_verified;
    int64_t tx_error, rx_error;      /* conservative unsigned uncertainty, -1 if unknown */
    int64_t first_bound, last_bound; /* ns through actual effect, -1 if unknown */
    bool errors_known, first_proved, last_proved;
    bool complete_slew;              /* false for normal asynchronous slew */
    struct ntp_ts nonce;
} Evidence;
typedef struct {
    Binding id;
    Stamp ready, sent;
    struct ntp_ts nonce;
    bool known, reserved, spent;
} Journal;
typedef struct {
    Evidence ev;
    Journal *journal;
    bool accepted, entered, committed, jump;
    int64_t expected;
    int status;
    long constant;
    Wide low2, high2;
    const char *why;
} Guard;
static Guard *guard; /* One in-memory fixture, single writer, no live adapter. */

static Wide wide_abs(Wide x) { return x < 0 ? -x : x; }
static Wide maxwide(Wide x, Wide y) { return x > y ? x : y; }
static Wide stamp_ns(struct timespec t) {
    if (t.tv_sec < 0 || t.tv_nsec < 0 || t.tv_nsec >= SEC) return -1;
    return (Wide)t.tv_sec*SEC + t.tv_nsec;
}
static bool same(Binding a, Binding b) {
    return a.window && a.window==b.window && a.guest && a.guest==b.guest &&
           a.service && a.service==b.service && a.left && a.left==b.left &&
           a.right && a.right==b.right && a.source && a.source==b.source &&
           a.epoch && a.epoch==b.epoch;
}
static bool valid(Witness w, Binding id) {
    return w.left_verified && w.right_verified && w.continuous && same(w.id,id)
        && w.at.real>0 && w.at.mono>0 && w.at.boot>=w.at.mono;
}
static bool ordered(Stamp a, Stamp b) {
    Wide m=(Wide)b.mono-a.mono, r=(Wide)b.real-a.real, k=(Wide)b.boot-a.boot;
    return m>=0 && r>=0 && k>=0 && wide_abs(k-m)<MS && wide_abs(r-m)<3*MS;
}
static bool reject(const char *reason) {
    guard->why=reason;
    return false;
}
static bool equal_stamp(Stamp a, Stamp b) {
    return a.real==b.real && a.mono==b.mono && a.boot==b.boot;
}
static bool registered(const Journal *j, const Evidence *e) {
    return j && j->known && !j->spent && j->reserved && same(j->id,e->barrier.id) &&
           equal_stamp(j->ready,e->barrier.at) && equal_stamp(j->sent,e->sent.at) &&
           j->nonce.sec==e->nonce.sec && j->nonce.frac==e->nonce.frac;
}
static bool begin_once(void) {
    Journal *j=guard->journal;
    if (!j || !j->known || j->reserved || j->spent) return reject("closed");
    /* An interrupted or rejected one-shot exchange has no automatic retry. */
    j->reserved=true;
    return registered(j,&guard->ev) || reject("registration");
}
static bool timely(Witness w, int64_t bound) {
    const Evidence *e=&guard->ev;
    Stamp a=e->sent.at, b=w.at;
    if (!valid(w,e->barrier.id) || !ordered(a,b)) return reject("generation_or_time");
    if (bound < 0) return reject("unknown_bound");
    Wide elapsed=maxwide((Wide)b.real-a.real,maxwide((Wide)b.mono-a.mono,(Wide)b.boot-a.boot));
    Wide tail=(Wide)bound+e->tx_error+e->rx_error;
    if (elapsed+tail >= LIFE || (Wide)b.boot+tail >= e->cutoff_boot)
        return reject("expired");
    return true;
}
static Wide ntp_ns(struct ntp_ts t, bool upper) {
    Wide ticks=((Wide)be32toh(t.sec)<<32)+be32toh(t.frac);
    return ((ticks*SEC+(upper?UINT32_MAX:0))>>32)-(Wide)OFFSET_1900_1970*SEC;
}
static bool admissible(Wide lo, Wide hi, Wide lo2, Wide hi2) {
    return 0<lo && lo<=hi && hi<=SEC && 0<lo2 && lo2<=hi2 && hi2<=2*(Wide)SEC;
}
static bool before_account(const Manager *m, const struct ntp_msg *p, const struct timespec *rx) {
    const Evidence *e=&guard->ev;
    Stamp a=e->sent.at, ready=e->barrier.at;
    Journal *j=guard->journal;
    if (!registered(j,e) ||
        guard->accepted || guard->entered) return reject("closed");
    if (!valid(e->barrier,e->barrier.id) || !valid(e->sent,e->barrier.id) ||
        !ordered(ready,a) || a.mono<=ready.mono || a.boot<=ready.boot ||
        a.real<=ready.real)
        return reject("activation");
    if (!e->errors_known || e->tx_error<0 || e->rx_error<0 || e->tx_error>=100*MS || e->rx_error>=100*MS)
        return reject("uncertainty");
    if ((Wide)a.real-ready.real<=e->tx_error || (Wide)a.mono-ready.mono<=e->tx_error ||
        (Wide)a.boot-ready.boot<=e->tx_error) return reject("activation");
    if (!e->return_verified || e->first_restriction<=0 ||
        e->first_restriction>ready.boot || e->return_reserve<=0 ||
        (Wide)e->cutoff_boot+e->return_reserve-e->first_restriction>300*(Wide)SEC)
        return reject("return_window");
    if (!(e->nonce.sec || e->nonce.frac) || !m->pending ||
        p->origin_time.sec!=e->nonce.sec || p->origin_time.frac!=e->nonce.frac ||
        stamp_ns(m->trans_time)!=a.real || stamp_ns(m->trans_time_mon)!=a.boot)
        return reject("exchange");
    if (!e->first_proved) return reject("unknown_bound");
    if (!timely(e->receive,e->first_bound)) return false;
    Wide d=stamp_ns(*rx), span=d-a.real;
    if (span<=e->tx_error+e->rx_error || d>e->receive.at.real || span+e->rx_error+e->tx_error>=LIFE)
        return reject("arrival");
    /* An unqualified leap transition, signed negative delay or ambiguous era
     * is outside this one forward correction. */
    if (NTP_FIELD_LEAP(p->field)!=0 || be16toh(p->root_delay.sec)>=32768)
        return reject("source");
    Wide delay=((Wide)be16toh(p->root_delay.sec)<<16)+be16toh(p->root_delay.frac);
    Wide disp=((Wide)be16toh(p->root_dispersion.sec)<<16)+be16toh(p->root_dispersion.frac);
    Wide error=3*MS+e->tx_error+e->rx_error+((delay+2*disp)*SEC+131071)/131072;
    Wide x=ntp_ns(p->recv_time,false), X=ntp_ns(p->recv_time,true);
    Wide y=ntp_ns(p->trans_time,false), Y=ntp_ns(p->trans_time,true);
    if (x<=0 || X>y || Y-x>span-e->tx_error-e->rx_error) return reject("server_order");
    /* Conservative bounds for source minus guest and for twice the exact NTP
     * estimate. The sign and upper limit must hold for both entire intervals. */
    Wide lo=y-d-error, hi=X-a.real+error;
    guard->low2=x+y-a.real-d-2*error;
    guard->high2=X+Y-a.real-d+2*error;
    if (!admissible(lo,hi,guard->low2,guard->high2)) return reject("range");
    /* Match this release’s double conversion and exact timex encoding too. */
    double origin=ts_to_d(&m->trans_time)+OFFSET_1900_1970;
    double dest=ts_to_d(rx)+OFFSET_1900_1970;
    double off=((ntp_ts_to_d(&p->recv_time)-origin)+(ntp_ts_to_d(&p->trans_time)-dest))/2;
    if (!(off>0 && off<=1)) return reject("converted");
    guard->jump=off>=NTP_MAX_ADJUST;
    guard->expected=(int64_t)(off*SEC);
    /* The poll controller updates the time constant after sampling. */
    guard->status=(guard->jump?0:STA_PLL)|(m->rtc_local_time?STA_UNSYNC:0);
    guard->accepted=true;
    return true;
}
static bool before_effect(const struct timex *tx) {
    const Evidence *e=&guard->ev;
    Journal *j=guard->journal;
    if (!guard->accepted || guard->entered || !registered(j,e)) return reject("closed");
    if (!ordered(e->receive.at,e->final.at) ||
        !ordered(e->barrier.at,e->final.at)) return reject("discontinuity");
    if (!e->last_proved) return reject("unknown_bound");
    if (!timely(e->final,e->last_bound)) return false;
    Wide work=maxwide((Wide)e->final.at.real-e->receive.at.real,
        maxwide((Wide)e->final.at.mono-e->receive.at.mono,(Wide)e->final.at.boot-e->receive.at.boot));
    if (work+e->last_bound>e->first_bound) return reject("bound_changed");
    const unsigned common=ADJ_STATUS|ADJ_NANO|ADJ_MAXERROR|ADJ_ESTERROR;
    Wide actual;
    if (tx->modes==(common|ADJ_SETOFFSET)) {
        if (!guard->jump) return reject("branch");
        if (tx->time.tv_usec<0 || tx->time.tv_usec>=SEC) return reject("encoding");
        actual=(Wide)tx->time.tv_sec*SEC+tx->time.tv_usec;
    } else if (tx->modes==(common|ADJ_OFFSET|ADJ_TIMECONST)) {
        if (guard->jump) return reject("branch");
        if (!e->complete_slew) return reject("unbounded_slew");
        actual=tx->offset;
    } else return reject("mode");
    if (tx->status!=guard->status || tx->constant!=guard->constant || tx->maxerror || tx->esterror) return reject("status");
    if (actual!=guard->expected || actual<=0 || actual>SEC ||
        2*actual<guard->low2 || 2*actual>guard->high2) return reject("encoded_range");
    /* Single-writer stand-in for an irreversible, durable claim. */
    j->spent=true;
    guard->entered=true;
    return true;
}
static int guarded_stub(const struct timex *tx) {
    if (!before_effect(tx)) { errno=EPERM; return -1; }
    if (fake_adjust(tx)<0) { guard->why="effect_error"; return -1; }
    guard->committed=true;
    guard->why="ok";
    return 0;
}
