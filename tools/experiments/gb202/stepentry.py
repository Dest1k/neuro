"""STEPENTRY1. Evaluate four predicates only. No project imports, captures or calls."""

import ast
import json
import sys
from hashlib import sha256
from pathlib import Path

if not (__debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.no_site):
    raise SystemExit("Run this snapshot with python3 -IBS and assertions enabled.")
src = Path(__file__).resolve().parents[3] / "tools" / "verify_fleet_window.py"
raw = src.read_bytes()
digest = sha256(raw).hexdigest()
if digest != "dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605":
    raise SystemExit("The verifier differs from the STEPENTRY1 snapshot.")
tree = ast.parse(raw)
(fn,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "verify_window"]
nodes = list(ast.walk(fn))
predicates = {}
messages = {}
for line in (161, 250, 255):
    (call,) = [
        n
        for n in nodes
        if isinstance(n, ast.Call)
        and n.lineno == line
        and isinstance(n.func, ast.Name)
        and n.func.id == "require"
    ]
    predicates[line], msg = call.args
    messages[line] = ast.literal_eval(msg)
(predicates[262],) = [n.test for n in fn.body if isinstance(n, ast.If) and n.lineno == 262]
assert not any(n.value == "completion_tokens" for n in nodes if isinstance(n, ast.Constant))
targets = {
    n.func.id: n.lineno
    for n in nodes
    if isinstance(n, ast.Call)
    and isinstance(n.func, ast.Name)
    and n.func.id in ("read_drains", "qualify_window")
}
assert targets == {"read_drains": 264, "qualify_window": 273}
assert not any(
    isinstance(n, ast.Call) and ast.unparse(n.func) not in ("type", "data.get")
    for expr in predicates.values()
    for n in ast.walk(expr)
)
code = {line: compile(ast.Expression(expr), src.name, "eval") for line, expr in predicates.items()}


def test(line, **values):
    return bool(
        eval(code[line], {"__builtins__": {}, "type": type, "int": int, "bool": bool}, values)
    )


# Model only the ordering of selected predicates. All omitted prerequisites are conditional.
positions = [(i, j) for i in range(8) for j in range(2 if i in (3, 6) else 1)]


def probe(finished, delta, tokens, slot, drain=True):
    data = {
        "finished": finished,
        "pool_acceptance_checked": False,
        "drain_events": drain,
        "calls": [],
    }
    for i, j in positions:
        if j == 0:
            data["calls"].append({"index": i, "controlled": 4 <= i <= 6, "batch": []})
        target = (i, j) == slot
        t = 100 * (i + 1)
        data["calls"][i]["batch"].append(
            {
                "ok": True,
                "first_ns": t,
                "last_ns": t + (delta if target else 20),
                "completion_tokens": tokens if target else 5,
            }
        )
    passed = 0
    out = {
        "finished": finished,
        "delta_ns": delta,
        "tokens": tokens,
        "slot": slot,
        "drain_events": drain,
    }

    def stop(line):
        return dict(
            out,
            stop=line,
            reason=messages[line],
            passed=passed,
            drain_reachable=False,
            qualification_reachable=False,
        )

    if not test(161, data=data):
        return stop(161)
    for i, call in enumerate(data["calls"]):
        if not test(250, call=call):
            return stop(250)
        for j, request in enumerate(call["batch"]):
            if not test(255, request=request, first=request["first_ns"], last=request["last_ns"]):
                assert (i, j) == slot
                return dict(stop(255), completed_groups=i, failed_slot=(i, j))
            passed += 1
    return dict(
        out,
        stop=None,
        passed=passed,
        completed_groups=len(data["calls"]),
        drain_reachable=test(262, data=data),
        qualification_reachable=True,
    )


cases = [probe(False, 1, 5, (1, 0)), probe(False, 0, 5, (1, 0))]
assert all(r["stop"] == 161 and r["passed"] == 0 for r in cases)
for index, slot in enumerate(positions):
    zero = probe(True, 0, 5, slot)
    assert zero["stop"] == 255 and zero["passed"] == index
    cases.append(zero)
    for tokens in (5, 1):
        one = probe(True, 1, tokens, slot)
        assert one["passed"] == 10 and one["drain_reachable"] and one["qualification_reachable"]
        cases.append(one)
cases.append(probe(True, 1, 1, (6, 1), drain=False))
assert not cases[-1]["drain_reachable"] and cases[-1]["qualification_reachable"]
print(
    json.dumps(
        {
            "source_sha256": digest,
            "predicates": {n: ast.unparse(e) for n, e in predicates.items()},
            "static_targets": targets,
            "reachability": "conditional only, no target executed",
            "cases": cases,
        },
        indent=2,
        sort_keys=True,
    )
)
