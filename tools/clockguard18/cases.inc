/* Synthetic times are integer ns. There are no waits, sockets or clock reads. */
#define A (1797683530LL*SEC)
#define B (1000LL*SEC)
static int fault;
static int effect_fixture(struct timex *tx) {
    switch (fault) {
        case 1: tx->status |= STA_INS; break;
        case 2: tx->time.tv_usec++; break;
        case 3: tx->time.tv_usec=SEC; break;
        case 4: tx->modes ^= ADJ_SETOFFSET|ADJ_OFFSET|ADJ_TIMECONST; break;
        case 5: tx->modes |= ADJ_FREQUENCY; break;
        case 6: guard->journal->known=false; break;
        case 7: tx->time.tv_sec=1; break;
        case 8: tx->time.tv_sec=-1; break;
        case 9: tx->constant++; break;
    }
    return guarded_stub(tx);
}
static sd_event_source ev=1;
static Manager live;
static Guard attempt;
static Journal ledger;
static Stamp when(int64_t delta) {
    return (Stamp){A+delta,B+delta,B+delta};
}
static struct ntp_ts server(int64_t delta) {
    Wide whole=(Wide)A+delta+(Wide)OFFSET_1900_1970*SEC;
    return wire((uint64_t)((whole<<32)/SEC));
}
static void remote(int64_t start) {
    packet.recv_time=server(start);
    packet.trans_time=server(start+MS);
}
static void fixture(void) {
    memset(trace,0,sizeof(trace));
    peer_ok=stamp_known=1;
    fail=errors=0;
    fault=0;
    live=(Manager){.pending=true,.current_server_name=&ev,.current_server_address=&ev,
        .request_nonce=wire(91),.trans_time=ts(A),.trans_time_mon=ts(B),
        .packet_count=1,.poll_interval_usec=32*USEC_PER_SEC,
        .poll_interval_min_usec=32*USEC_PER_SEC,.poll_interval_max_usec=2048*USEC_PER_SEC,
        .root_distance_max_usec=NTP_ROOT_DISTANCE_MAX_USEC};
    Witness w={.id={71,2,3,4,5,6,7},.left_verified=true,.right_verified=true,.continuous=true};
    attempt=(Guard){.ev={.barrier=w,.sent=w,.receive=w,.final=w,.nonce=wire(91),
                       .first_restriction=B-10LL*SEC,.cutoff_boot=B+200LL*SEC,
                       .errors_known=true,.first_proved=true,.last_proved=true,
                       .return_reserve=90LL*SEC,.return_verified=true,
                       .first_bound=5*MS,.last_bound=MS},
                    .journal=&ledger,.why="native"};
    ledger=(Journal){.id=w.id,.known=true,.nonce=wire(91),.ready=when(-SEC),.sent=when(0)};
    guard=&attempt;
    attempt.ev.barrier.at=when(-SEC);
    attempt.ev.sent.at=when(0);
    attempt.ev.receive.at=when(102*MS);
    attempt.ev.final.at=when(103*MS);
    packet=(struct ntp_msg){.field=36,.stratum=2,.origin_time=wire(91)};
    arrival=ts(A+101*MS);
    remote(650*MS); /* +600 ms estimate */
}
static void run(const char *name,const char *reason,const char *events,int counted,int spent) {
    Evidence *e=&attempt.ev;
    decision=(triple_timestamp){e->final.at.real/1000,e->final.at.mono/1000,e->final.at.boot/1000};
    Manager shadow=live;
    uint64_t pre=live.packet_count;
    int rc=begin_once()?manager_receive_response(&ev,-1,EPOLLIN,&shadow):-EPERM;
    /* All original resources are inert fixtures. Discard sample/filter changes
     * on every failure, including a failure after the one permitted call. */
    if (rc==0 && attempt.committed) live=shadow;
    const char *seq=trace[0]?trace:"-";
    printf("%s %s %s %"PRIu64" %d\n",name,attempt.why,seq,live.packet_count-pre,ledger.spent);
    if (strcmp(reason,attempt.why) || strcmp(events,seq)) fprintf(stderr,"%s expected=%s,%s observed=%s,%s\n",name,reason,events,attempt.why,seq);
    assert(strcmp(reason,attempt.why)==0 && strcmp(events,seq)==0);
    assert(live.packet_count==pre+counted && live.synchronized==counted);
    assert(ledger.spent==spent && attempt.committed==counted);
    if (!counted) assert(live.samples_idx==0 && !live.jumped && live.origin_time.tv_sec==0);
    if (!attempt.accepted) assert(shadow.packet_count==pre);
}
#define DENY(n,why,...) do { fixture(); __VA_ARGS__; run(#n,why,"-",0,0); } while(0)
static void at_end(int64_t ns) {
    attempt.ev.first_bound=ns-102*MS;
    attempt.ev.final.at=when(ns-MS);
    attempt.ev.last_bound=MS;
}
static void resume(Journal previous,int nonce) {
    fixture();
    ledger=previous;
    live.request_nonce=packet.origin_time=attempt.ev.nonce=wire(nonce);
}
int main(void) {
    Evidence *e=&attempt.ev;
    assert(admissible(1,SEC,1,2*(Wide)SEC));
    assert(!admissible(0,SEC,1,2*(Wide)SEC));
    assert(!admissible(1,SEC+1,1,2*(Wide)SEC));
    assert(!admissible(1,SEC,0,2*(Wide)SEC));
    assert(!admissible(1,SEC,1,2*(Wide)SEC+1));

    fixture(); run("forward","ok","JMB",1,1);
    Journal previous=ledger;
    resume(previous,91); run("same_nonce","closed","-",0,1);
    resume(previous,92); run("fresh_nonce_after_restart","closed","-",0,1);
    fixture(); fail=1; run("kernel_refusal","effect_error","J",0,1);
    previous=ledger;
    resume(previous,92); run("retry_after_refusal","closed","-",0,1);
    fixture(); ledger.spent=true; run("lost_ack_or_inflight","closed","-",0,1);
    fixture(); stamp_known=0; run("reject_before_retry","native","-",0,0);
    previous=ledger;
    resume(previous,91); run("retry_after_discard","closed","-",0,0);
    DENY(all_witnesses_replaced,"registration",e->barrier.id.left++;e->sent.id.left++;
         e->receive.id.left++;e->final.id.left++);
    DENY(activation_replaced,"registration",e->barrier.at=when(-2*SEC));
    DENY(unknown_journal,"closed",ledger.known=false);
    DENY(other_window,"registration",ledger.id.window++);
    DENY(left_unconfirmed,"activation",e->barrier.left_verified=false);
    DENY(right_unconfirmed,"activation",e->barrier.right_verified=false);
    DENY(ack_lost_at_send,"activation",e->sent.right_verified=false);
    DENY(early,"activation",ledger.ready=e->barrier.at=when(1));
    DENY(at_barrier,"activation",ledger.ready=e->barrier.at=when(0));
    DENY(restart,"generation_or_time",e->receive.id.service++);
    DENY(epoch_lost,"generation_or_time",e->final.id.epoch++);
    DENY(guest_changed,"generation_or_time",e->final.id.guest++);
    DENY(peer_changed,"generation_or_time",e->final.id.right++);
    DENY(source_changed,"generation_or_time",e->final.id.source++);
    DENY(ack_lost_final,"generation_or_time",e->final.left_verified=false);
    DENY(wrong_server,"native",peer_ok=0);
    DENY(foreign_nonce,"native",packet.origin_time=wire(92));
    DENY(no_outstanding,"native",live.pending=false);
    DENY(no_kernel_stamp,"native",stamp_known=0);
    DENY(no_nonce_binding,"registration",e->nonce=wire(92));
    DENY(wrong_send,"exchange",live.trans_time.tv_nsec++);
    DENY(uncertain_send,"uncertainty",e->tx_error=100*MS);
    DENY(uncertain_recv,"uncertainty",e->rx_error=-1);
    DENY(leap_pending,"source",packet.field|=64);
    DENY(stratum_invalid,"native",packet.stratum=0);
    DENY(root_distance,"native",packet.root_dispersion.sec=htons(6));
    DENY(negative_delay,"native",packet.root_delay.sec=htons(65535));
    DENY(server_reversed,"server_order",packet.recv_time=server(652*MS));
    DENY(server_too_long,"server_order",packet.trans_time=server(800*MS));
    DENY(nonpositive_span,"arrival",arrival=ts(A));
    DENY(future_arrival,"arrival",arrival=ts(A+110*MS));
    DENY(unknown_errors,"uncertainty",e->errors_known=false);
    DENY(unproved_initial,"unknown_bound",e->first_proved=false;e->first_bound=0);
    DENY(unproved_final,"unknown_bound",e->last_proved=false;e->last_bound=0);
    DENY(unknown_horizon,"unknown_bound",e->first_bound=-1);
    DENY(unknown_at_effect,"unknown_bound",e->last_bound=-1);
    DENY(horizon_overrun,"bound_changed",e->final.at=when(108*MS));
    DENY(overflow,"expired",e->first_bound=INT64_MAX);
    DENY(no_continuity,"generation_or_time",e->receive.continuous=false);
    DENY(realtime_jump,"discontinuity",e->final.at.real+=5*MS);
    DENY(suspend,"discontinuity",e->final.at.boot+=MS);
    DENY(late_arrival,"expired",arrival=ts(A+1401*MS);e->receive.at=when(1402*MS));
    DENY(late_processing,"expired",e->receive.at=when(1402*MS));
    DENY(late_final,"expired",e->final.at=when(1402*MS));
    DENY(at_expiry,"expired",at_end(LIFE));
    DENY(past_expiry,"expired",at_end(LIFE+1));
    fixture(); at_end(LIFE-1); run("just_in_time","ok","JMB",1,1);
    DENY(at_return_cutoff,"expired",e->cutoff_boot=B+107*MS);
    DENY(window_overrun,"return_window",e->cutoff_boot++);
    DENY(missing_first_restriction,"return_window",e->first_restriction=0);
    DENY(return_unverified,"return_window",e->return_verified=false);
    DENY(no_return_reserve,"return_window",e->return_reserve=0);
    DENY(earlier_restriction,"return_window",e->first_restriction--);
    DENY(uncertain_activation,"activation",ledger.ready=e->barrier.at=when(-MS); e->tx_error=MS);
    DENY(span_unproven,"arrival",e->tx_error=55*MS; e->rx_error=55*MS);
    DENY(unknown_boot,"generation_or_time",e->receive.at.boot=0);
    DENY(reversed_final,"discontinuity",e->final.at=when(101*MS));
    DENY(negative,"range",remote(-500*MS));
    DENY(zero,"range",remote(50*MS));
    DENY(center_positive_low_negative,"range",remote(55*MS));
    DENY(center_inside_high_above,"range",remote(1000*MS));
    DENY(above_one_second,"range",remote(1100*MS));
    DENY(dispersion_above,"range",remote(995*MS);packet.root_dispersion.frac=htons(512));
    fixture(); remote(997*MS); run("upper_inclusive","ok","JMB",1,1);
    DENY(upper_plus_one_ns,"range",remote(997*MS+1));
    DENY(lower_boundary_zero,"range",remote(103*MS+1));
    DENY(negative_command,"range",remote(-5*MS));
    DENY(negative_stamp,"arrival",arrival.tv_nsec=-1);
    DENY(non_normalized_stamp,"arrival",arrival.tv_nsec=SEC);
    DENY(slew_no_completion,"unbounded_slew",remote(250*MS));
    fixture(); remote(250*MS); e->complete_slew=true; run("synthetic_slew","ok","SMB",1,1);
    fixture(); remote(449*MS); e->complete_slew=true; run("below_step","ok","SMB",1,1);
    fixture(); remote(451*MS); run("above_step","ok","JMB",1,1);
    DENY(mutated_status,"status",fault=1);
    DENY(mutated_value,"encoded_range",fault=2);
    DENY(mutated_encoding,"encoding",fault=3);
    DENY(mutated_branch,"branch",fault=4);
    DENY(mutated_mode,"mode",fault=5);
    DENY(lost_ledger,"closed",fault=6);
    DENY(mutated_high,"encoded_range",fault=7);
    DENY(mutated_negative,"encoded_range",fault=8);
    DENY(mutated_slew_constant,"status",remote(250*MS);e->complete_slew=true;fault=9);
    DENY(spike,"spike",live.packet_count=5;live.samples[0].delay=0.01;remote(130*MS));
    return 0;
}
