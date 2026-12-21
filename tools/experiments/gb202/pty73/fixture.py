import json
import os
from pathlib import Path
import signal
import sys
import time


path = Path(sys.argv[1])
terminated = False


def record(event):
    entry = {
        "event": event,
        "time_monotonic_ns": time.monotonic_ns(),
        "pid": os.getpid(),
        "pgid": os.getpgrp(),
        "sid": os.getsid(0),
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, sort_keys=True) + "\n")


def handle_term(signum, frame):
    global terminated
    record("term_begin")
    time.sleep(0.2)
    record("term_end")
    terminated = True


def handle_hup(signum, frame):
    record("hup")
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGHUP)


signal.signal(signal.SIGTERM, handle_term)
signal.signal(signal.SIGHUP, handle_hup)
record("start")
while not terminated:
    signal.pause()
record("exit")
