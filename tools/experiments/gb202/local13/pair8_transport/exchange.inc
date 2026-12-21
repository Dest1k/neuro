import os
import select
import shlex

# One process per operation. No ticket, operation or code before the guard.
# Use the same PVE guest-agent calls as qm. No host files or service.
PREPARE = r"""
use strict;
use warnings;
use Time::HiRes qw(clock_gettime CLOCK_BOOTTIME);
use PVE::QemuConfig;
use PVE::QemuServer::Agent;
use JSON;
use Digest::SHA;
sub stamp { clock_gettime(CLOCK_BOOTTIME) }
my ($vm,$limit) = @ARGV;
die unless $vm =~ /^[1-9][0-9]*$/ && $limit =~ /^(21|48|78)$/;
open my $f, '<', $INC{'PVE/QemuServer/Agent.pm'} or die;
die unless Digest::SHA->new(256)->addfile($f)->hexdigest eq '0000000000000000000000000000000000000000000000000000000000000000';
close $f;
alarm 6;
$| = 1;
print "R" or die;
my $frame = do { local $/; <STDIN> };
die unless defined($frame) && length($frame)>68 && length($frame)<60068;
my ($len,$sum) = unpack('Na64',substr($frame,0,68));
my $body = substr($frame,68);
die unless length($body)==$len && Digest::SHA::sha256_hex($body) eq $sum;
my $start = stamp();
alarm $limit+2;
PVE::Cluster::cfs_update();
my $conf = PVE::QemuConfig->load_config($vm);
my $res = PVE::QemuServer::Agent::qemu_exec($vm,$conf,$body,['/usr/bin/python3','-IB','-']);
my $pid = $res->{pid};
die unless defined($pid) && $pid =~ /^[1-9][0-9]*$/;
while (stamp()-$start < $limit) {
    my $out = PVE::QemuServer::Agent::qemu_exec_status($vm,$conf,0+$pid);
    if ($out->{exited}) {
        die if stamp()-$start >= $limit;
        print encode_json($out) or die;
        exit 0;
    }
    Time::HiRes::sleep(0.10);
}
die "expired";
"""


def channel(cmd, limit):
    match = re.fullmatch(r"qm guest exec ([1-9][0-9]*) --timeout 21 --pass-stdin 1 -- /usr/bin/python3 -IB -",cmd[-1])
    assert match and limit in (21,48,78)
    assert cmd[0] == "ssh" and all(x in cmd for x in ("BatchMode=yes","StrictHostKeyChecking=yes","UpdateHostKeys=no"))
    remote = shlex.join(["/usr/bin/perl","-e",PREPARE,match[1],str(limit)])
    return subprocess.Popen([*cmd[:-1],remote],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,bufsize=0)


def frame(payload):
    assert 0 < len(payload) < 60000
    return len(payload).to_bytes(4,"big") + sha256(payload).hexdigest().encode("ascii") + payload


def exchange(cmd, archive, args, guard, record, send_check):
    payload, codec = body(archive,args)
    message = frame(payload)
    limit = {"smoke":48, "resources":78}.get(args["op"],21)
    guard()
    opening = clock()
    proc = channel(cmd,limit)
    try:
        while not select.select([proc.stdout],[],[],.2)[0]:
            guard()
            assert clock()-opening < 3*NS, "channel setup timeout"
        assert os.read(proc.stdout.fileno(),1) == b"R" and proc.poll() is None
        guard()
        send_check(clock())
        before = clock()
        assert 0 < before-opening < 3*NS, "stale channel"
        # This is the first point at which the process can receive a frame.
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(proc.communicate,input=message,timeout=limit+3)
            while not wait([future], timeout=.25).done:
                try:
                    guard()
                except BaseException:
                    if proc.poll() is None:
                        proc.kill()
                    raise
            stdout, stderr = future.result()
        after = clock()
        result = subprocess.CompletedProcess(cmd,proc.returncode,stdout,stderr)
        row = response(result,codec,len(payload),before,after)
        row["opening_boot"] = opening
        record(row)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=2)
        for pipe in (proc.stdin,proc.stdout,proc.stderr):
            pipe.close()
    if "refused" in row:
        raise RuntimeError(("guest refused",args["op"],row["refused"],row["places"]))
    if args["op"] not in ("status","cancel"):
        assert 0 < after-opening < (limit+4)*NS, "total timeout"
        observed(row,limit)
        guard()
    return row
