"""Count bank requests assuming a single 32-bit shared load per Four."""
import collections
from pathlib import Path
import sys

home = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
for name in ("compact-bt.bin", "compact-bt-next.bin"):
    raw = (home / name).read_bytes()
    selectors = raw[128*5120:]
    if len(raw) != 663552 or max(selectors) >= 128:
        raise ValueError("invalid input")
    histogram = collections.Counter()
    for start in range(0, 4096, 32):
        for half in (0, 16):
            for t in range(4):
                for sign in (0, 1):
                    addresses = [selectors[2*(start+half+t+4*(lane&3))+sign] * 8 + lane//4
                                 for lane in range(32)]
                    # The same address within one instruction is a broadcast.
                    banks = collections.Counter(a % 32 for a in set(addresses))
                    histogram[max(banks.values())] += 1
    n = sum(histogram.values())
    print(name, "loads", n, "peak_distinct_words_per_bank", dict(sorted(histogram.items())),
          "mean", round(sum(k*v for k,v in histogram.items()) / n, 4))
