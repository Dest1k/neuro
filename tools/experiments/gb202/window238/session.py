# SPDX-License-Identifier: MIT
"""Adapt the pinned W32 session in memory. No file or operator entry points."""
import ast
from hashlib import sha256


SESSION_SHA256 = "7b777a1d98a69041242b0ca2b2b1a62444a4d4344efb1a1b32b34ea6dac2acb9"
OPERATOR_SHA256 = "4a70164c6c294c47f74cee32856436d484adce681c7b1be6d8589ac50296058f"
RETIRE_SHA256 = "395ffce9d6781999be1cf060a9b1f3a486078266622834234ca60a09fb756cba"

# The entry records the scope at assignment. Check the current charter and
# scope separately so that the later owner decision cannot rewrite history.
ENTRY_SCOPE_SHA256 = "f37f6f284b3533307063235bc6e692fec90629d87e8795b36d3f76dcc1d9aba8"
CHARTER_SHA256 = "5b98e44a087bedc1982099f0fecbce1e40f20f36f6fde65015ced99b5f7dddfc"
SCOPE_SHA256 = "cd5f123d224d7e99245434b94949baf539a44514be7c860628422975706d9d69"


def _pin(text, digest):
    if type(text) is not str or sha256(text.encode("utf-8")).hexdigest() != digest:
        raise ValueError("unexpected session or operator source")


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("missing or ambiguous session edit")
    return source.replace(old, new, 1)


def adapt_retire(text: str, timing) -> str:
    """Return local_retire81.py for this total guest budget, excluding preparation."""
    _pin(text, RETIRE_SHA256)
    total = timing.total_s
    if type(total) is not int or total <= 0:
        raise ValueError("invalid guest budget")
    result = _once(text, 'restored["elapsed_ns"] < 300_000_000_000',
                   'type(restored["elapsed_ns"]) is int and '
                   f'0 < restored["elapsed_ns"] < {total * 10**9}')
    compile(result, "<retire238>", "exec")
    return result


def _bind_retire(source, retire, timing, *, reverse=False):
    if retire is None:
        return source
    digest = sha256(adapt_retire(retire, timing).encode()).hexdigest()
    before, after = (digest, RETIRE_SHA256) if reverse else (RETIRE_SHA256, digest)
    anchor = "assert sha(v81/'local_retire81.py')=="
    if source.count(anchor + repr(before)) != 2:
        raise ValueError("expected both retirement checks")
    return source.replace(anchor + repr(before), anchor + repr(after))


def _edits(timing):
    total, prepare, issue, timeout = (timing.total_s, timing.prepare_s,
                                      timing.issue_s, timing.timeout_s)
    if (any(type(n) is not int or n <= 0 for n in (total, prepare, issue, timeout))
            or issue != prepare + total or prepare <= 16 or timeout < total):
        raise ValueError("inconsistent issue, launch or observation budget")

    # Apply these edits after the existing pair specialization. The archive is
    # still read and authenticated by the unmodified session preamble.
    # Six seconds from ready to launch, then ten to the guest BOOTTIME cut.
    operator_edits = (
        (" deadline=t+300*10**9",
         f" deadline=t+{issue}*10**9\n"
         " def require_launch_budget238():\n"
         f"  if not t<=stamp()<deadline-({total}+16)*10**9:\n"
         "   raise TimeoutError('insufficient preparation and recovery budget')"),
        ("budget_s=300,expires_epoch=start+300,",
         f"budget_s={issue},expires_epoch=start+{issue},"),
        (" save(folder/'intent.json',meta)\n ledger_hash=append_record(",
         " require_launch_budget238()\n save(folder/'intent.json',meta)\n"
         " require_launch_budget238()\n ledger_hash=append_record("),
        (" assert stamp()+6*10**9<deadline", " require_launch_budget238()"),
        ("  response=transport(name,'guest',code,timeout)",
         "  if name=='launch':require_launch_budget238()\n  response=transport(name,'guest',code,timeout)"),
        ("requests=2,control=True,limit_s=300", f"requests=2,control=True,limit_s={total}"),
        ("stamp=submitted['at']),325)", f"stamp=submitted['at']),{timeout})"),
    )
    before = "start_src=_pair_start(start_src)\nexec(start_src)"
    after = (
        "start_src=_pair_start(start_src)\n"
        f"for _before238,_after238 in {operator_edits!r}:\n"
        " if start_src.count(_before238)!=1:raise ValueError('unexpected operator template')\n"
        " start_src=start_src.replace(_before238,_after238,1)\n"
        "exec(start_src)"
    )
    return (
        (before, after),
        (" assert sha(ch)=='2e4c3631882f9ba9d9ff8e26c3c84cf066f0f71abecff0f4fe8f7d5d523a8b6c'"
         " and sha(scope)==ent['scope']",
         f" assert ent['scope']=='{ENTRY_SCOPE_SHA256}'\n"
         f" assert sha(ch)=='{CHARTER_SHA256}' and sha(scope)=='{SCOPE_SHA256}'"),
        # Preserve cut-relative times in the report. The guest starts its
        # recovery budget earlier, before arming the timer and closing access.
        ("assert events['armed']<0<=events['released']<=events['restored']<300*10**9",
         "assert events['budget']<=events['armed']<0<=events['released']<=events['restored']"
         f"<events['budget']+{total}*10**9"),
        # Two concurrent requests can accumulate two durations in one window.
        ("0<=x<300 and delta(k+'_seconds_count')==2",
         f"0<=x<2*{total} and delta(k+'_seconds_count')==2"),
    )


def _assemble_verified(generated, operator):
    """Run only the pinned string builder. Neither entry point is executed."""
    nodes = ast.parse(generated).body
    first = next(i for i, n in enumerate(nodes)
                 if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "start_src")
    builder = nodes[first:first + 5]
    if [type(n) for n in builder] != [ast.Assign, ast.Assign, ast.FunctionDef, ast.Assign, ast.For]:
        raise ValueError("unexpected session builder")
    # No imports, filesystem, live state, calls into the session or exec(start_src).
    namespace = {"__builtins__": {"ValueError": ValueError}, "lines": operator.splitlines(True)}
    exec(compile(ast.Module(builder, []), "<pair-builder>", "exec", optimize=0), namespace)
    return namespace["start_src"]


def check(generated: str, operator: str, timing, *, retire: str | None = None) -> None:
    """Check the session offline. Supply the original retirement text for a bundle."""
    _pin(operator, OPERATOR_SHA256)
    original = _bind_retire(generated, retire, timing, reverse=True)
    for old, new in reversed(_edits(timing)):
        original = _once(original, new, old)
    _pin(original, SESSION_SHA256)
    compile(generated, "<session238>", "exec")
    launch = _assemble_verified(generated, operator)
    compile(launch, "<operator238>", "exec")


def adapt(source: str, operator: str, timing, *, retire: str | None = None) -> str:
    """Generate the session. For a bundle pass the original local_retire81.py.

    Include adapt_retire(retire, timing) in the same new kit. Omitting retire
    leaves the archived retirement checks in place for session-only analysis.
    """
    _pin(source, SESSION_SHA256)
    _pin(operator, OPERATOR_SHA256)
    generated = source
    for old, new in _edits(timing):
        generated = _once(generated, old, new)
    generated = _bind_retire(generated, retire, timing)
    check(generated, operator, timing, retire=retire)
    return generated
