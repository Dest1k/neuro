"""Negative input in the test controller. Preserve the service's clean exit."""
from pathlib import Path
import runpy

base = runpy.run_path(str(Path(__file__).with_name("preseal.py")))
load, once = base["load"], base["once"]
s = load("supervisor.c", "47b3aff1ea0b93b55e7823393634dd7a195d2aa29ce670d255524fb15191641b")
h = load("guest-check", "54d52fd0fed307d074d96aa1240bb8e4f44e6b3ccf789a91c9c72aba9cde6eae")
c = load("controller.c", "0ea16174e1cb98228001867d4d60a042bc39ae60bff4e7fefbbab212ebd4c1a5")
s = once(s, 'claim(ROOT "silent")', 'claim(ROOT "invalid")')
s = once(s, 'SILENCE request=', 'INVALID request=')
s = once(s, 'SILENT_END', 'INVALID_END')
s = once(s, '!bad&&!ev[3].revents&&ev[0].revents==POLLIN&&relay_rc==-1',
         'bad&&!ev[3].revents&&!ev[0].revents&&relay_rc==38')
s = once(s, '!access(ROOT "silent",F_OK)&&start>=last+R7_TTL&&start<last+700000000',
         '!access(ROOT "invalid",F_OK)&&start>=last&&start<last+R7_TTL')
c = once(c, '        usleep(200000);',
         '        if(x.offset==30.25)while(ns(CLOCK_MONOTONIC_RAW)-t0<45*NS)usleep(20000);\n'
         '        usleep(200000);')
# Only the deliberately killed test controller should have failed.
h = once(h, '  ctl reset-failed qcontroller.service qclock.service',
         '''  [ "$(ctl show qcontroller.service -p Result --value)" = signal ]
  ctl reset-failed qcontroller.service''')
for name, data in [("supervisor.c", s), ("guest-check", h), ("controller.c", c)]:
    Path("boundlab", name).write_text(data)
