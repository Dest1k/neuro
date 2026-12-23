# SPDX-License-Identifier: MIT
"""Adapt the existing four-card observer for one finite GPU0 worker.

The input comes from the operator's checked build. Keep the site bindings,
PHASE21, all physical checks, and BCEXIT7. Only the finite worker's start,
end and context evidence differ from those of a persistent executor.
"""
import re

_HELPERS = '''
import json as _ctx_json


def _offline_retiring(w, now):
    # The worker resets CUDA by itself. NVML may report it empty in a poll
    # already running when D is sent. Neither that poll nor this marker can
    # send E. ExitBarrier still requires a poll started after D and EOF.
    t, s = w.trial, w.state
    _need(not t.closed and t.observed == s["observed"] >= 2 and t.worker is not None
          and s["pid"] == t.worker.pid, "compute owner", gpu=0)
    t.parent.live(t.parent.pid)
    t.worker.live(t.worker.pid)
    if s["retire_ns"] is None:
        s["retire_ns"] = now


def _offline_context(w, lo, hi, memory):
    # This runs only after observe_ranks accepted all four cards. Remove
    # the four inference contexts from the worker-only .ctx projection.
    s = w.state
    if s["released"]:
        return
    owner = None
    if s["pid"] is not None and not s["absent"]:
        used = memory.get(s["pid"])
        _need(type(used) is int and 0 < used < 2**63, "memory query", gpu=0)
        owner = [s["pid"], used]
    row = [lo, hi, [owner, None, None, None]]
    w.contexts.append((_ctx_json.dumps(row, separators=(",", ":")) + "\\n").encode("ascii"))


'''

_COMMANDS = '''
    def _worker_command(self, command, spawn, until_ns, check):
        # The sampler owns this lock. The parent starts its child immediately,
        # so launch and attachment must fit between two complete samples.
        _need(self._trace.mode == "trial" and command == "launch" and self._worker is None
              and callable(spawn) and (check is None or callable(check))
              and type(until_ns) is int and monotonic_ns() < until_ns, "unexpected command")
        self._fresh()
        trial, barrier = spawn()
        _need(type(trial.uid) is int and trial.uid > 0 and trial.uid == trial.parent.uid,
              "compute owner", gpu=0)
        bindings = {"0": (trial, barrier, check)}
        self._worker = bind_ranks(("0",), bindings, _Worker, until_ns)
        self._worker[0].contexts = []
        self._fresh()

    def launch_worker(self, spawn, until_ns, check=None):
        return self._command(("launch", spawn, until_ns, check))

    def worker_contexts(self):
        with self._record_lock:
            self._faults.check()
            self._fresh()
            _need(self._worker is not None and self._worker[0].state["released"],
                  "compute owner", gpu=0)
            return tuple(self._worker[0].contexts)

'''


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected physical observer template")
    return source.replace(old, new)


def adapt_board(src: str) -> str:
    """Return a self-contained board module, preserving all operator pins."""
    out = _once(src, "class _Worker:", _HELPERS + "class _Worker:")
    for condition, stamp in (("if b.pending or b.requested:", "now"),
                             ('elif s["observed"]:', "hi")):
        out = _once(out, condition + '\n            _need(s["retire_ns"] is not None, "compute owner", gpu=0)',
                    condition + f"\n            _offline_retiring(self, {stamp})")
    after = "w.after(nv.used_by_pid[i], self._fresh)"
    line = re.search(r"(?m)^( +)" + re.escape(after) + "$", out)
    if line is None:
        raise ValueError("missing full observation")
    out = _once(out, after, "_offline_context(w, lo, hi, nv.used_by_pid[i])\n" + line[1] + after)
    # A complete observation must fit twice *inside* each 150 ms pause.
    # This is the polling delay only. held_memory checks the actual evidence.
    out = _once(out, '"trial": .019', '"trial": .010')
    start = out.index("    def _worker_command(self, command, *args):")
    end = out.index("    def worker_states(self):", start)
    out = out[:start] + _COMMANDS + out[end:]
    compile(out, "board.py", "exec")
    return out
