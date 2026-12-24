# SPDX-License-Identifier: MIT
"""Specialize the guest identity checks of an in-memory UPGRADE103 copy."""

import ast
from hashlib import sha256
import json


_CONTROL = "controller.py"
_JOB = "release/job.py"
_INVENTORY = "release/inventory.inc"
_STAGE = "release/stage.inc"
_OLD = "release/old.py"
_NEW = "release/new.py"
_PINS = {
    _CONTROL: "4c6a91d476263cc008d1ed520ef603fb575b4ec4301231ca833d4eac30c25278",
    _INVENTORY: "a00b141a7309de773061f9dde3d9e2ea0b743e8e9e62ebeb5b5c5a8958d0abe3",
    _STAGE: "85bd27be421c13f8ff4a5422406e16ae21a1c03ee414cf8bcfb69480203781d1",
    _OLD: "a5f1a64a6afe8c89c4a350a70ff522a64c7850b45ee57aaa003a3c7d2aec26e9",
    _NEW: "1f288701ea0025ff34cb58a656b11ba8f962cf7957d54a4b54d5595568f17ba1",
}
_POSTCHECK = "110b0e7a2ff63cb49e23442cf0103b89ed2a98310a8cafdb8495d57056350717"
_STATUS = "7e73c77f35092d24837d5ee5609b923a8cc6051f77728346e06170743cc0e1d7"
_ENV = ("ORIGINAL_VIP=", " for folder,attrs in zip(list(module.parents)[:3],")
_INODE = " assert ident28(module.lstat())=="
_JOB_FIELDS = (*_ENV, "expected=", "ORIGINAL_GENERATION19=", "RANKS19=",
               "BIRTHS19=", _INODE, "PROFILE_SHA=")
_JOB_PIN = "3d029d96bdb43e6d29bb4bc4633807f753e43a0f99b2449d8be669b3a63e5ea7"


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _require(ok):
    if not ok:
        raise ValueError("inconsistent UPGRADE241 identity or source")


def _literals(source, *names):
    values = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = getattr(node.targets[0], "id", None)
            if name in names:
                _require(name not in values)
                values[name] = ast.literal_eval(node.value)
    _require(values.keys() == set(names))
    return values


def _snapshot(postcheck, status):
    _require(type(postcheck) is str and _digest(postcheck) == _POSTCHECK)
    _require(type(status) is dict)
    canonical = json.dumps(status, sort_keys=True, separators=(",", ":"), allow_nan=False)
    _require(_digest(canonical) == _STATUS)
    data = status["data"]
    facts = _literals(postcheck, "expect", "expected", "RANKS19", "BIRTHS19")
    inv, site = facts["expect"], facts["expected"]
    _require(all(site[key] == value for key, value in inv.items()))
    _require(data["base"] == inv["app_hash"] == _PINS[_OLD] and data["candidate"] == _PINS[_NEW])
    _require(data["open"] and data["service_unchanged"] and not data["units"])
    _require(data["guard"] == site["protection"] and site["protection"]["safe"])
    _require(inv["PROXY"] == int(inv["services"]["inference-auth-proxy"]["MainPID"]))
    # postcheck.inc reports the revision under "generation". APPGEN is
    # independently bound to the gateway process in both B48 samples.
    floor, last = site["floor"], site["last_seen"]
    for row in (floor, last):
        _require(row["open"] and row["interval"] is None and row["pending"] == 0)
        _require(row["pid"] == inv["PROXY"] and row["generation"] == inv["APPGEN"])
        _require(row["revision"] == data["generation"] and row["unknown"] == data["unknown"])
        _require(row["admitted"] == row["active"] + row["completed"] + row["unknown"])
    _require(last["at"] > floor["at"] and all(last[k] >= floor[k]
                                             for k in ("admitted", "completed", "refused")))
    return facts


def _line(source, old, new):
    _require(source.splitlines().count(old) == 1 and source.count(old + "\n") == 1)
    return source.replace(old + "\n", new + "\n", 1)


def _origin(source, indent, last):
    """Keep the original live read. The historical sample is a lower bound."""
    checks = [
        f"eq19('revision',{last['revision']},row['revision'])",
        f"eq19('unknown',{last['unknown']},row['unknown'])",
        f"eq19('at',None,None,row['at']>{last['at']})",
    ]
    for key in ("admitted", "completed", "refused"):
        checks.append(f"eq19('{key}',None,None,row['{key}']>={last[key]})")
    return _line(source, indent + "eq19('revision',88,row['revision'])",
                 "\n".join(indent + check for check in checks))


def adapt(files: dict[str, str], postcheck: str, status: dict) -> dict[str, str]:
    """After clock241 and gateway replacement, before issue and final hashes.

    The clock adapter authenticates job.py before transforming it. Here the
    original identity fields, including the B48-matched address and directory
    attributes, must still be intact. No live origin is created by this step.
    """
    _require(type(files) is dict and type(files.get(_JOB)) is str)
    for key, pin in _PINS.items():
        _require(type(files.get(key)) is str and _digest(files[key]) == pin)
    job = files[_JOB]
    fields = [s for s in job.splitlines() if s.startswith(_JOB_FIELDS)]
    _require(_digest("\n".join(fields)) == _JOB_PIN)
    facts = _snapshot(postcheck, status)
    inv, site = facts["expect"], facts["expected"]
    original = _literals(job, "expected", "ORIGINAL_GENERATION19", "RANKS19",
                         "BIRTHS19", "ORIGINAL_VIP", "PROFILE_SHA")
    _require(_digest(original["ORIGINAL_VIP"] + ":30000") == site["listener"])
    _require(original["PROFILE_SHA"] == inv["profile"])
    previous = _literals(files[_INVENTORY], "expect")["expect"]
    _require(previous.keys() == inv.keys() and previous["services"].keys() == inv["services"].keys())
    updates = dict(expected={k: site[k] for k in original["expected"]},
                   ORIGINAL_GENERATION19=inv["APPGEN"],
                   RANKS19=facts["RANKS19"], BIRTHS19=facts["BIRTHS19"])
    for k, value in updates.items():
        job = _line(job, f"{k}={original[k]!r}", f"{k}={value!r}")
    job = _line(job, _INODE + repr(previous["file"]), _INODE + repr(inv["file"]))
    last = site["last_seen"]
    rev = last["revision"]
    prefix = "        eq19('revision',prior['revision'],row['revision'],row['revision'] in "
    job = _line(job, prefix + "(88, 90))", prefix + f"({rev}, {rev + 2}))")
    inventory = _line(files[_INVENTORY], f"expect={previous!r}", f"expect={inv!r}")
    out = files.copy()
    out[_JOB] = _origin(job, "    ", last)
    out[_INVENTORY] = _origin(inventory, " ", last)
    out[_CONTROL] = _origin(files[_CONTROL], "        ", last)
    identity = "module_stat=" + repr(previous["file"])
    _require(out[_CONTROL].count(identity) == 1)
    out[_CONTROL] = out[_CONTROL].replace(identity, "module_stat=" + repr(inv["file"]), 1)
    out[_STAGE] = _line(files[_STAGE], " eq19('revision',88,first['revision'])",
                        f" eq19('revision',{rev},first['revision'])")
    for key in (_JOB, _INVENTORY, _CONTROL, _STAGE):
        ast.parse(out[key], filename=key)
    return out
