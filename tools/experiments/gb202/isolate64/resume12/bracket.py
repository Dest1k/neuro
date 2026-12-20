"""Preserve broad checks and narrowly bracket MONOTONIC, without retrying samples."""
from hashlib import sha256
from pathlib import Path

path = Path("boundlab/supervisor.c")
if path.resolve() != Path.cwd() / path or sha256(path.read_bytes()).hexdigest() != (
    "46c7b4d9ef0f2a140ebf39fc195a5c658e2daad0142d02be8952a28544fc685e"
):
    raise SystemExit("unexpected base")
source = path.read_text()
for old, new in [
    ("a,m,w,u,b;", "a,m,w,u,b,close;"),
    ("p.m=ns(CLOCK_MONOTONIC);", "p.m=ns(CLOCK_MONOTONIC);p.close=ns(CLOCK_MONOTONIC_RAW);"),
    ("p.b>=p.a&&p.b-p.a<500000", "p.b>=p.close&&p.close>=p.a&&p.b-p.a<500000"),
    ("b.a>prev.b&&b.a-prev.b<150000000", "b.a>prev.b&&b.close-prev.a<150000000"),
    ("(b.a-prev.b)*1019969", "(b.a-prev.close)*1019969"),
    ("(b.b-prev.a)*1019971", "(b.close-prev.a)*1019971"),
    ("label,n,lo,hi,dm,b.a-a.b,b.b-a.a,", "label,n,lo,hi,dm,b.a-a.close,b.close-a.a,"),
    ("CHECK((b.a-a.b)*1019969<=dm*1000000&&dm*1000000<=(b.b-a.a)*1019971);",
     """CHECK((b.a-a.close)*1019969<=dm*1000000&&dm*1000000<=(b.close-a.a)*1019971);
    /* Even the shortest plausible raw interval must cover this mono delta. */
    CHECK(dm*1000000<=(b.a-a.close)*1020000);"""),
]:
    if source.count(old) != 1:
        raise SystemExit("unexpected template " + old)
    source = source.replace(old, new)
path.write_text(source)
