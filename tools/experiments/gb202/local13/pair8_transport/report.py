"""Read recorded samples offline. Return only durations, without site details."""
from pathlib import Path
import json
import sys


def delta(row):
    ns = 10**9
    start, end = row["start"], row["end"]
    guest = end[2]-start[2]
    prep = row["sent_boot"]-row.get("opening_boot",row["sent_boot"])
    elapsed = row["received_boot"]-row["sent_boot"]
    assert prep >= 0 and elapsed > 0 and guest > 0
    assert abs(end[1]-start[1]-guest) < 20_000_000
    assert abs(end[0]-start[0]-guest/ns) < .1
    extra = elapsed-guest
    return dict(size=row["wire_bytes"],setup_ns=prep,guest_ns=guest,external_ns=extra,
                full_external_ns=extra+prep,exchange_in_range=-20_000_000<extra<2*ns)


def report(arm, sample, small, large):
    a,d,s,b = (json.loads(Path(p).read_bytes()) for p in (arm,sample,small,large))
    assert 0<d["guest"]["guest_ns"]<=d["qm_ns"]<=d["host_ns"]<=d["total_ns"]
    assert not any("refused" in x for x in (a,s,b))
    return dict(arm=delta(a),diagnosis=dict(guest_ns=d["guest"]["guest_ns"],
                qm_extra_ns=d["qm_ns"]-d["guest"]["guest_ns"],
                host_other_ns=d["host_ns"]-d["qm_ns"],
                outside_host_ns=d["total_ns"]-d["host_ns"]),small=delta(s),large=delta(b))


if __name__=="__main__":
    assert __debug__
    print(json.dumps(report(*sys.argv[1:]),sort_keys=True,indent=2))
