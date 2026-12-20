"""Fault-only guest. A rejected RAW observation must lead to the protective path.
No new rate sample is taken, no acceptance of the accelerated state is possible.
"""
from pathlib import Path
import runpy

once = runpy.run_path(str(Path(__file__).with_name("preseal.py")))["once"]
p = Path("boundlab/supervisor.c")
text = once(p.read_text(), '    observe_rate("active",6*NS);', r"""    /* Fault injection, never eligible for continuing acceleration. */
    continuous();
    long long t1=ns(CLOCK_MONOTONIC_RAW);
    usleep(1000);
    long long t2=ns(CLOCK_MONOTONIC_RAW);
    if(t2-t1<500000||!frozen_owner)finish(2);
    printf("REFUSAL accepted=0 retry=0 observed=%lld delta=%lld\n",t2,t2-t1);""")
# The initial clean-rate observation routine stays available for other guest policies.
text = once(text, 'static void observe_rate(', 'static __attribute__((unused)) void observe_rate(')
text = once(text, '    finish(expected?0:2);',
            '''    printf("REFUSAL_END eligible=0 returned=%d\\n",expected);
    finish(expected?0:2);''')
p.write_text(text)
