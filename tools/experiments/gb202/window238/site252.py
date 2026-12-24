# SPDX-License-Identifier: MIT
"""Rebind pair249 guest texts in memory. Never load a controller or issue a grant."""
import ast
from hashlib import sha256
import re

from tools.experiments.gb202.window238 import bindings, gateway, origin249


_JOB, _STAGE, _POST = "release/job.py", "release/stage.inc", "release/post.py"
_WORKER = {"worker_generation", "uuid"}
_REFRESHED = {"floor", "last_seen", "reconciled", "stock", "birth", "miner", "group_end", "services"}
_COUNTS = ("admitted", "completed", "refused", "unknown")


def _require(ok):
    if not ok:
        raise ValueError("inconsistent pair configuration")


def _literal(src, key):
    node, = (n for n in ast.parse(src).body if isinstance(n, ast.Assign)
             and len(n.targets) == 1 and getattr(n.targets[0], "id", None) == key)
    value = ast.literal_eval(node.value)
    _require(src.splitlines()[node.lineno - 1] == f"{key}={value!r}")
    return value


def _change(src, key, old, new):
    line = f"{key}={old!r}"
    _require(src.count(line) == 1)
    return src.replace(line, f"{key}={new!r}", 1)


def _identity(cfg, origin):
    _require(all(cfg[k] == origin[k] for k in origin.keys() - _REFRESHED))
    services = cfg["services"]
    _require(services.keys() == origin["services"].keys())
    _require(all(services[k] == origin["services"][k] for k in services if k != "srbminer-workload"))
    generation = cfg["generation252"]
    _require(re.fullmatch("[0-9a-f]{32}", generation) and int(generation, 16)
             and generation != origin["APPGEN"])
    for key in ("stock", "birth", "miner"):
        _require(type(cfg[key]) is int and cfg[key] > 0)
    _require(cfg["stock"] > 1 and cfg["stock"] != cfg["PROXY"] and cfg["miner"] >= origin["miner"])
    _require(type(cfg["group_end"]) is list and len(cfg["group_end"]) == 2
             and all(type(v) is int and v > 0 for v in cfg["group_end"]))
    return generation


def _check_pair(cfg, origin, previous, old, *, order="BA"):
    _require(order in ("BA", "AB"))
    _require(origin["app_hash"] == gateway.RESULT_SHA256 and old["app_hash"] == gateway.BASE_SHA256)
    _require(origin.keys() == old.keys() - _WORKER - {"physical_uuids"})
    _require(origin["APPGEN"] != old["APPGEN"] and origin["PROXY"] != old["PROXY"])
    _require(cfg.keys() == old.keys() | {"generation252"})
    _require(cfg["physical_uuids"] == old["physical_uuids"])
    for key in ("wire", "template"):
        origin249._wire(origin[key])
        _require(origin[key][0] == old[key][0] + len(b',"continuous_usage_stats":true')
                 and origin[key][1] != old[key][1])
    generation = _identity(cfg, origin)
    # Worker identity belongs to B in either position. A never owns one.
    worker = order[0 if previous is None else 1] == "B"
    if worker:
        _require(_WORKER <= old.keys() and cfg["uuid"] == cfg["physical_uuids"][0])
        _require(generation == cfg["worker_generation"] != old["worker_generation"])
    else:
        _require(not _WORKER.intersection(old))
    if previous is None:
        _require(all(cfg[k] == v for k, v in origin.items()))
        return

    # The second leg uses a new generation and the actual restored floor.
    _require(previous["physical_uuids"] == cfg["physical_uuids"])
    _require(generation != _identity(previous, origin))
    if worker:
        _require(previous.keys() == cfg.keys() - _WORKER)
    else:
        _require(previous.keys() == cfg.keys() | _WORKER)
        _require(previous["uuid"] == cfg["physical_uuids"][0])
        _require(previous["generation252"] == previous["worker_generation"])
    _require(all(previous[k] == v for k, v in origin.items()))
    prior, floor, last = previous["last_seen"], cfg["floor"], cfg["last_seen"]
    pin = cfg["reconciled"]
    _require(pin == (cfg["PROXY"], cfg["APPGEN"], floor["at"], floor["unknown"])
             and all(type(pin[i]) is int for i in (0, 2, 3)))
    _require(floor["active"] == floor["pending"] == 0)
    for row in (floor, last):
        _require(row["pid"] == cfg["PROXY"] and row["generation"] == cfg["APPGEN"])
        _require(all(type(row[k]) is int and row[k] >= 0
                     for k in (*_COUNTS, "pid", "at", "revision", "active", "pending")))
        _require(row["open"] is True and row["interval"] is None
                 and row["revision"] == previous["floor"]["revision"] + 2)
        _require(row["admitted"] == row["completed"] + row["active"] + row["unknown"])
        _require(all(row[k] >= prior[k] for k in _COUNTS))
        prior = row
    _require(previous["last_seen"]["at"] < floor["at"] <= last["at"])


def _rebind_job(bundle, cfg, *, origin, previous=None, order="BA"):
    """Update an authenticated request bundle after any guard edit and post relink.

    Pass the actual first expected dict as previous for the second leg.
    The caller verifies the first return, its fresh config,
    the operation ledger, nonce uniqueness and the final inventory separately.
    """
    try:
        job, stage = bundle[_JOB], bundle[_STAGE]
        old = _literal(job, "expected")
        before = _literal(stage, "expect")
        _require(before.keys() == origin249._STAGE and all(before[k] == old[k] for k in before))
        _require(_literal(job, "NEW") == old["app_hash"])
        _require(job.count("len(data)==expected['template'][0]") == 3)
        _require("continuous_usage_stats=True" in bundle["release/client.py"])
        _check_pair(cfg, origin, previous, old, order=order)
        new = _change(job, "NEW", old["app_hash"], cfg["app_hash"])
        new = _change(new, "expected", old, cfg)
        out = dict(bundle)
        out[_JOB] = new
        out[_STAGE] = _change(stage, "expect", before, {k: cfg[k] for k in before})
        out[_POST] = bindings._link(bundle[_POST], "assert __debug__ and src.resolve()==src "
                                    "and hashlib.sha256(src.read_bytes()).hexdigest()==", job, new)
        for key in (_JOB, _STAGE, _POST):
            compile(out[key], key, "exec", dont_inherit=True)
        return out
    except (AttributeError, IndexError, KeyError, SyntaxError, TypeError) as exc:
        raise ValueError("invalid pair sources or configuration") from exc


# Immutable W32 monitor templates. No driver, sampling thread or guest code
# outside the two pinned definitions is needed to exercise the binding.
_BOARD = "release/board.py"
_BOARD_PINS = {
    "A": "ac7649d9d7d010eb5e74e6b7725e838f504a00443742b6aca1142c1db653e792",
    "B": "7692edef2f793180d8edc6c165d4fc78751edf60a70ac6bb191a8e0078169c35",
}


def _trace_class(source):
    nodes = [n for n in ast.parse(source).body
             if (isinstance(n, ast.ClassDef) and n.name == "_Trace")
             or (isinstance(n, ast.FunctionDef) and n.name == "_need")]
    _require([n.name for n in nodes] == ["_need", "_Trace"])
    ns = {}
    exec(compile(ast.Module(nodes, []), "<offline trace>", "exec",
                 dont_inherit=True, optimize=0), ns)
    return ns["_Trace"]


def _monitor(source, job, leg):
    _require(sha256(source.encode()).hexdigest() == _BOARD_PINS[leg])
    stock = _literal(job, "expected")["stock"]
    node, = (n for n in ast.parse(job).body if isinstance(n, ast.Assign)
             and len(n.targets) == 1 and getattr(n.targets[0], "id", None) == "RANKS19")
    ranks = ast.literal_eval(node.value)
    _require(type(ranks) is list and len(ranks) == 4 and type(stock) is int and stock > 1
             and all(type(pid) is int and pid > 1 for pid in ranks)
             and len(set(ranks)) == 4 and stock not in ranks)
    _require(job.count("monitor=Monitor(expected['stock'],RANKS19)") == 1)
    # The job already checks the four process births and device layout.
    # Never infer the next stock process from a previous leg's monitor.
    source, n = re.subn(r'stock_pid == [0-9]+, "stock binding"',
                        f'stock_pid == {stock}, "stock binding"', source)
    _require(n == 1)
    source, n = re.subn(r'tuple\(ranks\) == \([0-9, ]+\), "rank binding"',
                        f'tuple(ranks) == {tuple(ranks)!r}, "rank binding"', source)
    _require(n == 1)
    trace = _trace_class(source)(stock, ranks)
    _require((trace.stock, trace.ranks, trace.mode) == (stock, tuple(ranks), "stock"))
    return source


def rebind(bundle, cfg, *, origin, previous=None, order="BA"):
    """Build the whole site-dependent inventory before packing or signing it."""
    if _BOARD not in bundle:
        raise ValueError("missing monitor template")
    out = _rebind_job(bundle, cfg, origin=origin, previous=previous, order=order)
    out[_BOARD] = _monitor(bundle[_BOARD], out[_JOB], order[0 if previous is None else 1])
    return out
