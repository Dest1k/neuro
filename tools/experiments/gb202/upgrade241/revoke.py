# SPDX-License-Identifier: MIT
"""Fence forward mutations in the authenticated, generation-adjusted job."""

from textwrap import indent


_GATE = '''
def current241(stage):
    # No service-manager calls in the fence. Full identity checks remain
    # in watchdog(). Re-read the pinned live timer even before the hook runs.
    assert not have('opened') and not have('released')
    proof=readrec('watch-ready')
    due=due241()
    assert proof['due']==readrec('armed')['due']==due
    read241(proof['pid'],proof['fd'],due)
    early58(stage)

@contextlib.contextmanager
def switch_lock241(stage=None):
    # The primary never waits to resume behind a rollback. A recovery owner
    # finishes the interrupted step before another owner may reconcile it.
    with (base/'mutex').open('a') as f:
        fcntl.flock(f.fileno(),fcntl.LOCK_EX | (fcntl.LOCK_NB if stage else 0))
        if stage:
            current241(stage)
        yield

'''


def adapt(job: str) -> str:
    """Apply after generation.adapt. Keep the existing timer, deadline and records."""
    if type(job) is not str:
        raise ValueError("expected job source")

    def once(old, new):
        nonlocal job
        if job.count(old) != 1:
            raise ValueError("unexpected recovery source fragment")
        job = job.replace(old, new, 1)

    def protect(stage, first, last=None):
        line = "\n" + first
        if job.count(line) != 1:
            raise ValueError("unexpected mutation")
        start = job.index(line) + 1
        end = job.index("\n", job.index("\n" + last, start) + 1 if last else start)
        block = job[start:end]
        space = first[:len(first) - len(first.lstrip())]
        once("\n" + block + "\n",
             f"\n{space}with switch_lock241({stage!r}):\n" + indent(block, " ") + "\n")

    once("def watchpost241():\n"
         "    # An early exit must revoke the primary before waiting on its mutex.",
         _GATE + "def watchpost241():\n"
         "    # Serialize the revocation record with the last in-flight mutation.")
    once("        rec('rescue-start')\n",
         "        with switch_lock241():\n            rec('rescue-start')\n")
    once("   with (base/'mutex').open('a') as f:\n"
         "    fcntl.flock(f.fileno(),fcntl.LOCK_EX)\n", "   with switch_lock241():\n")
    once("  with (base/'mutex').open('a') as f,ac.lock():\n"
         "   fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)\n",
         "  with ac.lock():\n")
    once("     if have('budget'):restore53()",
         "     if have('budget'):\n"
         "      with switch_lock241():\n"
         "       if not have('released'):restore53()")

    protect("armed", " launch53(verifier,'verify',VERIFY58)")
    protect("ready", " ncheck(guard())")
    protect("ready", " launch53(side,'answer',135)")
    protect("ready", " bind55(line)")
    protect("mapping", " rec('entry')", " rec('cut',ttl_ms=ttl)")
    protect("stop", "    ncheck(finish_rules())")
    protect("stop", " rec('halt',drained=drained)", " ctl('stop',unit,timeout=6)")
    protect("exchange", " move53(ORIG,NEW)")
    protect("restart", " ctl('start',unit,timeout=6)")
    protect("commit", "    ncheck(handover5())")
    protect("commit", " rec('committed',started=True,", " open53()")
    # Staging the evidence can itself block. Recheck just before publication.
    once(" try: os.link(t,p)\n",
         " try:\n  if k=='committed':current241('commit')\n  os.link(t,p)\n")
    compile(job, "<revoke241>", "exec", dont_inherit=True, optimize=0)
    return job
