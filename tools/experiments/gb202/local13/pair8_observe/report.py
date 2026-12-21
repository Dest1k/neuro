"""Summarise two balanced batches of passive observations, without socket details."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys


def report(rows):
    assert "".join(label for label,_,_ in rows)=="ABBABAABBAABABBA"
    totals = {}
    for key in ("A","B"):
        samples, periods, retries = [], [], Counter()
        for label,ok,history in rows:
            if key != label:
                continue
            assert ok is True and 2 <= len(history) <= 8
            last = 0
            streak = 0
            for state,t in history:
                assert last < t < 250_000_000 and streak < 2
                samples.append(t-last)
                last = t
                streak = streak+1 if state=="paired" else 0
                if state!="paired":
                    assert state in ("receive-queue","sender","unmatched","send-queue")
                    retries[state]+=1
            assert streak==2
            periods.append(last)
        totals[key] = dict(samples=len(samples),sample_median_ns=median(samples),
                           periods=len(periods),period_median_ns=median(periods),
                           period_max_ns=max(periods),misses=dict(retries))
    return totals


if __name__=="__main__":
    assert __debug__
    print(json.dumps(report(json.loads(Path(sys.argv[1]).read_bytes())),indent=2))
