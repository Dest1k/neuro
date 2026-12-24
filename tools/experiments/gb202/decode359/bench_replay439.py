# SPDX-License-Identifier: MIT
"""Synthetic CPU microbenchmark. Print interval count and median us for both readers."""
from time import perf_counter_ns
from statistics import median
from tools.experiments.gb202.decode359 import overlap359 as old, replay439, windows436
from tools.experiments.gb202.decode359.test_overlap359 import card, GRID, CLOCK



def main():
    rows = {str(i):card(i,5) for i in range(4)}
    for row in rows.values():
        progress=b"".join(f"NPROG1 {t} {(t-140)//15 * GRID} 10\n".encode() for t in range(145,216,5))
        row["output"]=row["output"].replace(b'NDRAIN2 3',progress+b'NDRAIN2 3')
    for n in (1,2,16):
        kwargs=dict(intervals=[(145+i*4,149+i*4) for i in range(n)],elapsed_ns=(10,410),clock_id=CLOCK,tiles_per_attempt=GRID)
        functions = [lambda:windows436.combine(rows,summarize=old.summarize,**kwargs),lambda:replay439.combine(rows,**kwargs)]
        assert functions[0]()==functions[1]()
        values = [[],[]]
        for r in range(10):
            for i in ([0,1] if r%2==0 else [1,0]):
                start=perf_counter_ns()
                for j in range(20):functions[i]()
                values[i].append((perf_counter_ns()-start)/20000)
        print(n,*(round(median(series),2) for series in values))



if __name__ == "__main__":
    main()
