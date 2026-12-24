"""Connect the LIVE19 witness to the independent guest timer. No issuing or transport."""
from alarm import now, recv, send, require, read_alarm, peer, boot, asdict, GAP, NS, valid
from phases import Phases


def evidence(sock, identity, plan, msg):
    pid = int(identity['MainPID'])
    require(peer(sock)[0]==pid and msg['pid']==pid and msg['unit']==identity['InvocationID'])
    require(msg['boot']==boot() and msg['plan']==asdict(plan))
    due = plan.deadline_ns - plan.reserve_ns
    require(type(msg['fd']) is int and msg['fd'] >= 0 and msg['due']==due)
    stamp = read_alarm(pid,msg['fd'],due)
    require(0 <= stamp-msg['read'] < GAP)
    return dict(operation=plan.operation,generation=plan.generation,requested_due_ns=due,
                timer_due_ns=due,confirmed_ns=stamp,independent=True)


class Controller:
    """All callbacks run in the guest. The caller owns a single fresh operation.
    check must revalidate authority, C, calendar, protection and grant horizon.
    publish must update all lease consumers and read them back before returning.
    Closing the control socket requests recovery, never a new attempt.
    """
    def __init__(self, sock, identity, check, publish, limit):
        self.sock, self.identity = sock, dict(identity)
        self.check, self.publish, self.limit = check, publish, limit
        self.trace = None
        self.used = False
        self.alive = False
        self.revision = 0

    def send(self, **msg):
        send(self.sock,msg)
        return recv(self.sock)

    def verify(self, plan, message):
        return evidence(self.sock,self.identity,plan,message)

    def arm(self, plan, pid, generation, read, **opts):
        require(not self.used)
        self.used = True
        try:
            valid(plan,self.limit)
            self.check(plan)
            msg = self.send(boot=boot(),plan=asdict(plan))
            armed = plan.arm(**self.verify(plan,msg))
            self.trace = Phases(pid,generation,read,window=armed,**opts)
            self.check(plan)
            require(self.trace.end <= now() < plan.start_ns)
            self.alive = True
            return armed
        except BaseException:
            self.abort()
            raise

    def abort(self):
        self.alive = False
        self.sock.close()

    def finish(self):
        try:
            require(self.alive)
            send(self.sock, dict(cmd='return'))
        finally:
            self.abort()

    def heartbeat(self):
        try:
            require(self.alive)
            with self.trace.lock:
                require(self.trace.phase not in ('failed','opened'))
                plan = self.trace.window.plan
                self.check(plan)
                self.verify(plan,self.send(cmd='pulse',revision=self.revision))
                require(now()<self.trace.window.timer_due_ns)
        except BaseException:
            self.abort()
            raise

    def extend(self, candidate):
        try:
            require(self.alive)
            with self.trace.lock:
                old = self.trace.window
                phase = self.trace.phase
                require(phase in ('idle','draining'))
                cutoff = old.timer_due_ns
                if phase=='draining':
                    cutoff = min(cutoff,old.plan.start_ns+old.plan.drain_ns)
                valid(candidate,self.limit)
                self.check(old.plan)
                self.check(candidate)
                require(now()+NS<cutoff)
                rev = self.revision+1
                info = self.send(cmd='prepare',phase=phase,plan=asdict(candidate))
                self.verify(old.plan,info['old'])
                proposal = self.verify(candidate,info['new'])
                old.extend(candidate,**proposal)
                require(now()+NS<cutoff)
                self.publish(candidate,rev)
                updated = self.trace.extend(candidate,clock=now,**proposal)
                v = self.trace.extensions[-1]['verified_ns']
                self.check(candidate)
                require(now()+NS<cutoff and now()-v<GAP)
                ack = self.send(cmd='commit',revision=rev,phase=phase,verified=v)
                self.verify(old.plan,ack['retained'])
                self.verify(candidate,ack['pending'])
                require(now()+NS<cutoff and now()-v<GAP)
                committed = self.send(cmd='confirm',revision=rev,due=updated.timer_due_ns)
                self.verify(candidate,committed)
                self.check(candidate)
                require(now()<cutoff and now()-v<GAP)
                self.revision = rev
                return updated
        except BaseException:
            # A failed witness is terminal even if the gateway already changed.
            self.abort()
            raise
