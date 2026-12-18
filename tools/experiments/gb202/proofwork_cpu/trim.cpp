// SPDX-License-Identifier: MIT
// Test-only virtual clocks. Link the same gate as the real worker.
#include "neuro/inference_gate.hpp"
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <poll.h>
#include <sstream>
#include <string>
#include <thread>
#include <unistd.h>
namespace {
using namespace std::chrono;
using namespace neuro::host;
using I=std::int64_t;
I wall,mono;
int drops,writer;
bool hup_in_drop=false,expire_at_ack=false;
const std::thread::id owner=std::this_thread::get_id();
std::string testcase;
void need(bool yes,const char* why){
    if(!yes){std::cerr<<"FAIL "<<testcase<<" "<<why<<"\n";std::_Exit(2);}
}
void hangup(){need(writer>=0 && close(writer)==0,"close");writer=-1;}
void release(){
    need(std::this_thread::get_id()==owner,"dropper");
    ++drops;
    if(hup_in_drop)hangup();
}
std::string line(int n,int d=0,int trim=0,int delta=0){
    return "NIF1 "+std::to_string(wall+delta)+" "+std::to_string(n)+" "+std::to_string(d)+" "+std::to_string(trim)+"\n";
}
void send(const std::string& bytes){
    need(write(writer,bytes.data(),bytes.size())==ssize_t(bytes.size()),"write");
}
void advance(int by){wall+=by;mono+=by;}
}
extern "C" steady_clock::time_point __wrap__ZNSt6chrono3_V212steady_clock3nowEv(){
    return steady_clock::time_point(milliseconds(mono));
}
extern "C" system_clock::time_point __wrap__ZNSt6chrono3_V212system_clock3nowEv(){
    return system_clock::time_point(milliseconds(wall));
}
extern "C" int __real_poll(pollfd*,nfds_t,int);
extern "C" int __wrap_poll(pollfd* f,nfds_t n,int ms){
    int rc=__real_poll(f,n,ms);
    // In the non-captured refresh of the next hold, still_open runs
    // under the output lock immediately before the final ACK retest.
    if(expire_at_ack && n==1 && !ms && !f->events){
        expire_at_ack=false;
        mono+=350;
    }
    return rc;
}
namespace {
void exercise(const std::string& mode,int variant=0){
    testcase=mode;
    int ends[2];
    need(pipe(ends)==0,"pipe"); writer=ends[1];
    wall=10000;mono=1000;drops=0;hup_in_drop=expire_at_ack=false;
    std::ostringstream stream;
    std::atomic<int> state;
    std::atomic<bool> stop{false};
    std::atomic<std::uint64_t> tiles{0};
    const bool old=mode=="ordered1";
    const bool passive=mode=="no_hook";
    InferenceGate gate({},state,passive?nullptr:release,&stream,ends[0],old?nullptr:&tiles,old?"":std::string(32,'b'));
    gate.enable_proof_service();
    const auto has=[&](int n){
        return stream.str().find(std::string(old?"NDRAIN1 ":"NDRAIN2 ")+std::to_string(n)+" ")!=std::string::npos;
    };
    send(line(1,0,1));need(!gate.admit_prepared() && state==0 && has(1) && drops==!passive,"startup");
    drops=0;
    advance(1);send(line(2,1000));need(gate.admit_prepared() && state==1000,"grant");
    auto start=gate.begin_compute();
    bool blocked=false;
    try{gate.service_proof();}catch(const std::logic_error&){blocked=true;}
    need(blocked && !drops,"proof tick before return");
    advance(2);gate.finish(start);
    auto initial=stream.str();
    auto tick=[&]{
        gate.service_proof();
        need(stream.str()==initial && !tiles && state==1000,"early confirmation");
        need(!gate.permitted() && !gate.admit_prepared() && !gate.wait(stop),"early admission");
    };
    auto confirm=[&]{
        tiles=128;gate.confirm_attempt(false);
        need(stream.str().find("NRESUME1 2 ")==initial.size(),"completed grant lost");
    };
    auto closed=[&]{
        const auto text=stream.str();
        auto a=text.find("NPIPE1 CLOSED ");
        need(a!=std::string::npos && text.find("NPIPE1 CLOSED ",a+1)==std::string::npos,"closure count");
        need(!gate.admit_prepared() && state<0 && stream.str()==text && drops==1,"terminal closure");
    };
    auto finish_grant=[&](int seq,int duty){
        need(gate.admit_prepared() && state==duty,"lost following grant");
        auto s=gate.begin_compute();advance(1);gate.finish(s);tiles+=128;gate.confirm_attempt(true);
        need(stream.str().find("NRESUME1 "+std::to_string(seq)+" ")!=std::string::npos,"resume marker");
    };
    advance(7); // 1010 ms steady, initial warm publication
    if(mode=="bad"){
        std::string bad;
        switch(variant){
            case 0:bad=line(3,0,1);break;
            case 1:bad=line(5,0,1);break;
            case 2:bad=line(4,0,1,1);break;
            case 3:bad=line(4,0,1,-1);break;
            case 4:bad=line(4,100,1);break;
            case 5:bad="NIF1 garbage\n";break;
            case 6:bad="NIF1 10010 4 0";break;
            case 7:bad=std::string(100,'0')+"\n";break;
            case 8:bad=std::string(4095,'a')+"\n";break;
            default:std::abort();
        }
        send(line(3));tick();need(!drops,"warm");
        send(bad);tick();need(drops==1,"malformed fail-closed");
        send(line(4,1000));tick();confirm();need(!has(3) && !has(4),"ack on broken stream");closed();
    }else if(mode=="late_eof" || mode=="drop_eof" || mode=="before_eof" || mode=="mid_eof"){
        send(line(3));tick();need(!drops,"warm eof");
        if(mode=="before_eof"){hangup();tick();}
        else{
            hup_in_drop=mode=="drop_eof";
            send(line(4,0,1)+line(5,600));tick();need(drops==1,"missing trim");
            if(mode=="late_eof")hangup();
        }
        confirm();
        if(mode=="mid_eof"){
            need(has(3),"live ack missing");
            hangup();need(!gate.admit_prepared(),"grant on HUP");
        }else need(!has(3),"ack after EOF");
        need(!has(4),"suffix after EOF");closed();
    }else if(mode=="no_hook" || mode=="ordered1" || mode=="ordered2"){
        send(line(3));tick();need(!drops,"warm");
        advance(10);send(line(4,0,1));tick();
        need(drops==!passive,"trim before confirm");
        advance(10);confirm();need(has(3) && !has(4) && state==0,"ordered primary");
        advance(1);need(!gate.admit_prepared() && has(4) && state==0 && drops==!passive,"ordered trim");
        // Request ends at 1050, renew 1200, full idle grant at 1400.
        advance(169);send(line(5));need(!gate.admit_prepared() && has(5),"renew");
        advance(200);send(line(6,1000));finish_grant(6,1000);
        need(drops==!passive,"trim duplication");
        auto s=stream.str();need(s.find("NRESUME1 6 1401000000 1400000000 1003000000")!=s.npos,"clock model");
        std::cout<<"BEGIN "<<mode<<"\n"<<s<<"END\n";
    }else if(mode=="buffered"){
        // No time passes between confirm and service_control. A fresh HOLD
        // is already local, but neither a queued GRANT nor another read
        // should be pulled forward by this fast path.
        const bool multiple=variant==1;
        send(line(3)+(multiple?line(4):"")+line(multiple?5:4,0,1)+line(multiple?6:5,800));
        tick();need(drops==1,"missing urgent reclaim");
        confirm();need(has(3) && !has(4) && state==0,"unordered primary");
        if(variant==4){
            stop=true;
            const auto stable=stream.str();
            need(!gate.wait(stop) && stream.str()==stable && state==0,"stop consumed queued HOLD");
            stop=false;
        }
        if(variant==2)hangup();
        if(variant==3)expire_at_ack=true;
        gate.service_control();
        if(variant==2){
            need(!has(4) && state<0,"ack after close");closed();
        }else if(variant==3){
            need(!expire_at_ack && !has(4) && state<0,"expired buffered ACK");
        }else{
            need(has(4) && !has(5) && state==0,"cached wait delayed second HOLD");
            if(multiple){
                gate.service_control();
                need(has(5) && state==0,"cached wait delayed third HOLD");
            }
            const auto stable=stream.str();
            gate.service_control();
            need(state==0 && stream.str()==stable && drops==1 && tiles==128,"grant or duplicate");
            finish_grant(multiple?6:5,800);
        }
    }else if(mode=="warm_renew"){
        send(line(3)+line(4)+line(5,333));for(int i=0;i<50;++i)tick();
        confirm();need(has(3) && !gate.admit_prepared() && has(4) && !drops,"warm renewal");
        finish_grant(5,333);need(!drops,"warm released");
    }else if(mode=="warm_depth"){
        send(line(3));tick();advance(10);send(line(4));tick();advance(10);send(line(5,0,1));tick();
        need(drops==1,"trim hidden behind renewal");
        advance(130);tick();need(drops==1,"double trim");
        confirm();need(has(3) && !gate.admit_prepared() && has(4) && drops==1,"second warm order");
        need(!gate.admit_prepared() && has(5) && drops==1,"third trim not retained");
    }else if(mode=="depth"){
        // Probe the last eligible slot and the first beyond it, together and split.
        const int depth=variant<2?16:17;
        const int last=3+depth;
        std::string bytes=line(3);
        for(int i=4;i<=last;++i){
            if(variant%2){send(bytes);tick();need(!drops,"warm sequence");bytes.clear();}
            bytes+=line(i,0,i==last);
        }
        send(bytes+line(last+1,1000));tick();tick();
        need(drops==(depth==16),"incorrect horizon");
        confirm();need(has(3),"head missing");
        for(int i=4;i<=last;++i){
            need(!has(i) && !gate.admit_prepared() && has(i) && state==0,"replay order");
            need(drops==(depth==16 || i==last),"drop timing");
        }
        finish_grant(last+1,1000);
        // Reuse timer slots after their old TTL with entirely new records.
        advance(500);send(line(last+2,700));need(gate.admit_prepared(),"fresh admission");
        auto again=gate.begin_compute();advance(3);gate.finish(again);
        send(line(last+3)+line(last+4)+line(last+5,0,1)+line(last+6,500));
        gate.service_proof();
        need(drops==2 && !has(last+3) && !gate.admit_prepared(),"slot reuse");
        tiles+=128;gate.confirm_attempt(false);
        need(has(last+3) && !gate.admit_prepared() && has(last+4) &&
             !gate.admit_prepared() && has(last+5) && drops==2,"timer reuse TTL");
        finish_grant(last+6,500);
    }else if(mode=="mixed_expiry"){
        send(line(3));tick();advance(50);send(line(4));tick();advance(50);send(line(5));tick();
        advance(50);send(line(6,0,1)+line(7,800));tick();need(drops==1,"late escalation");
        mono+=250; // ages on the steady clock: 400,350,300,250 ms
        confirm();need(!has(3) && state<0,"stale 3");
        need(!gate.admit_prepared() && !has(4) && state<0,"stale 4");
        need(!gate.admit_prepared() && has(5) && state==0,"fresh 5");
        need(!gate.admit_prepared() && has(6) && state==0 && drops==1,"fresh 6");
        finish_grant(7,800);
    }else if(mode=="burst"){
        send(line(3));tick();send(line(4));tick();
        auto tail=line(5,0,1)+line(6,600);
        while(tail.size()<4096)tail+=line(7);
        send(tail);tick();confirm();
        need(!has(3) && !has(4) && state<0,"overfull input");closed();
    }else if(mode=="preview_grant" || mode=="revoked_grant" || mode=="coalesce"){
        auto suffix=line(4,700);
        if(mode=="revoked_grant")suffix+=line(5,0,1)+line(6,200);
        if(mode=="coalesce")suffix+=line(5,550);
        send(line(3)+suffix);tick();tick();need(!drops,"peek passed grant");
        confirm();need(has(3) && state==0,"advance past first hold");
        if(mode=="revoked_grant"){
            need(!gate.admit_prepared() && has(5) && drops==1,"grant ahead of queued revoke");
            finish_grant(6,200);
        }else if(mode=="coalesce")finish_grant(5,550);
        else finish_grant(4,700);
    }else if(mode=="abort"){
        send(line(3)+line(4,0,1)+line(5,1000));tick();gate.abort_proof();
        need(drops==1 && stream.str()==initial && state==-1 && !gate.permitted() && !gate.admit_prepared(),"ACK or admission on abort");
    }else if(mode=="duplicate_trim"){
        send(line(3)+line(4,0,1)+line(4,0,1)+line(5,1000));tick();tick();confirm();
        need(has(3) && !gate.admit_prepared() && has(4) && drops==1,"valid prefix");
        need(!gate.admit_prepared(),"duplicate admitted");closed();
    }else if(mode=="exact_expiry" || mode=="just_in_time" || mode=="expiry_under_lock" || mode=="expired_grant"){
        const bool positive=mode=="expired_grant";
        send(line(3)+(positive?line(4,800):line(4,0,1)));tick();
        need(drops==!positive,"preview dispatch");
        advance(1);confirm();need(state==0 && has(3),"ack3");
        // Hold wall near publication while steady reaches the original deadline.
        if(mode=="expiry_under_lock")expire_at_ack=true;
        else mono+=mode=="just_in_time"?348:349;
        need(!gate.admit_prepared() && !expire_at_ack,"stale grant or missing ACK time check");
        const bool fresh=mode=="just_in_time";
        need(has(4)==fresh && state==(fresh?0:-1) && drops==1,"wrong preview expiry");
        advance(1);send(line(5,1000));finish_grant(5,1000);
    }else if(mode=="head_expiry" || mode=="both_expire" || mode=="promote" || mode=="late_grant"){
        const bool both=mode=="both_expire",positive=mode=="late_grant";
        send(line(3));tick();advance(250);
        send(positive?line(4,900):line(4,0,1));tick();need(drops==!positive,"head preview");
        advance(both?350:100);
        if(mode=="promote" || positive){tick();tick();}
        confirm();need(!has(3) && drops==1,"expired head acknowledged or reclaim count");
        if(positive)finish_grant(4,900);
        else{
            if(mode!="promote")need(!gate.admit_prepared(),"unexpected admission");
            need(has(4)==!both && state==(both?-1:0),"suffix lost or expired ACK");
            send(line(5,1000));finish_grant(5,1000);
        }
    }else if(mode=="tail_fresh"){
        // A subsequent read is younger than the saved head. Its grant
        // remains usable until that read's original deadline.
        send(line(3)+line(4));tick();advance(40);
        send(line(5,0,1)+line(6,700));tick();need(drops==1,"fresh trim");
        mono+=349;
        confirm();need(!has(3) && state<0,"old head");
        need(!gate.admit_prepared() && !has(4),"warm deadline changed on append");
        need(!gate.admit_prepared() && has(5),"new trim aged as head");
        finish_grant(6,700);
    }else if(mode=="tail_limit"){
        std::string bytes;
        for(int i=3;i<=19;++i)bytes+=line(i);
        send(bytes+line(20,700));tick();need(!drops,"unexpected trim");
        mono+=350;confirm();
        for(int i=4;i<=20;++i)
            need(!gate.admit_prepared() && !has(i) && state<0,"expired tail past horizon");
        advance(1);send(line(21,900));finish_grant(21,900);
    }else if(mode=="tail_future"){
        send(line(3)+line(4,0,1)+line(5,700,0,1));tick();
        advance(2);confirm();
        need(has(3) && !gate.admit_prepared() && has(4),"valid prefix lost");
        need(!gate.admit_prepared(),"future grant became valid in buffer");
        closed();
    }else if(mode=="tail"){
        // All bytes are already in memory. An earlier trim ends the preview.
        // Consuming the unexamined suffix later must not restart its TTL.
        const bool grant=variant%2==0;
        const bool split=variant>=2;
        if(split){send(line(3));tick();advance(40);}
        send((split?std::string{}:line(3))+line(4,0,1)+line(5,grant?700:0));
        tick();need(drops==1,"missing trim");
        mono+=350; // the wall clock stays at the published millisecond
        confirm();need(!has(3) && state<0,"head revived");
        need(!gate.admit_prepared() && !has(4) && state<0,"trim revived");
        need(!gate.admit_prepared() && !has(5) && state<0,"buffered suffix revived");
        advance(1);send(line(6,800));finish_grant(6,800);
    }else if(mode=="fresh_after_both"){
        send(line(3)+line(4,0,1));tick();advance(350);tick();tick();
        send(line(5,0,1)+line(6,1000));tick();confirm();
        need(!has(3) && !has(4) && has(5) && drops==1,"reused stale trim");
        finish_grant(6,1000);
    }else std::abort();
    close(ends[0]);if(writer>=0)close(writer);
    std::cout<<"PASS "<<mode<<" "<<variant<<" "<<drops<<"\n";
}
}
int main(int argc,char** argv){
    alarm(9);
    if(argc==2){exercise("tail",std::stoi(argv[1]));return 0;}
    for(const char* x:{"ordered1","ordered2","no_hook","warm_renew","warm_depth","preview_grant",
        "revoked_grant","coalesce","abort","duplicate_trim","exact_expiry","just_in_time","expiry_under_lock",
        "expired_grant","head_expiry","both_expire","promote","late_grant","fresh_after_both",
        "late_eof","drop_eof","before_eof","mid_eof"})exercise(x);
    for(int i=0;i<9;++i)exercise("bad",i);
    for(int i=0;i<4;++i)exercise("depth",i);
    for(int i=0;i<5;++i)exercise("buffered",i);
    exercise("mixed_expiry");exercise("burst");
    for(int i=0;i<4;++i)exercise("tail",i);
    exercise("tail_fresh");exercise("tail_limit");exercise("tail_future");
}
