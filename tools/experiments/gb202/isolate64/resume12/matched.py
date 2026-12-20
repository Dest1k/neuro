"""Measure the guard clocks at the same events, before packet processing."""
from hashlib import sha256
from pathlib import Path

path = Path("boundlab/supervisor.c")
if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != (
    "3ed2a5931507c4a74c1940ffbd8f430b5e2ec572a5cbbf1e07024a17ecf27d78"
):
    raise SystemExit("unexpected base")
source = path.read_text()
for old, new in [
    ("long long begin=ns(CLOCK_BOOTTIME),last=begin,raw=ns(CLOCK_MONOTONIC_RAW);",
     """long long raw=ns(CLOCK_MONOTONIC_RAW),begin=ns(CLOCK_BOOTTIME),last=begin;
    long long close=ns(CLOCK_MONOTONIC_RAW);"""),
    ("        long long now=ns(CLOCK_BOOTTIME);",
     """        long long a=ns(CLOCK_MONOTONIC_RAW),now=ns(CLOCK_BOOTTIME),b=ns(CLOCK_MONOTONIC_RAW);
        if(b<a||b-a>=500000)break;"""),
    ("last=now;raw=ns(CLOCK_MONOTONIC_RAW);", "last=now;raw=a;close=b;"),
    ("long long end=ns(CLOCK_BOOTTIME),rd=ns(CLOCK_MONOTONIC_RAW)-raw;",
     r"""long long left=ns(CLOCK_MONOTONIC_RAW),end=ns(CLOCK_BOOTTIME),right=ns(CLOCK_MONOTONIC_RAW);
    long long rd=right-raw,lower=left-close;
    printf("ALIGNED raw_min=%lld raw_max=%lld start_span=%lld end_span=%lld\n",lower,rd,close-raw,right-left);
    CHECK(0<=close-raw&&close-raw<500000&&0<=right-left&&right-left<500000);
    CHECK(lower>0&&rd>=lower&&end-last>=rd-1000000&&100*(end-last)<=102*lower+100000000);"""),
]:
    if source.count(old) != 1:
        raise SystemExit("unexpected template " + old)
    source = source.replace(old, new)
path.write_text(source)
