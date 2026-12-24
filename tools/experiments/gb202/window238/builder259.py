# SPDX-License-Identifier: MIT
"""Freeze already verified A/B inputs for the operator's local prepare call.

The output includes private service bindings. Keep the rendered source out
of Git. It has no import dependency on the development checkout.
"""
import ast
import base64
import bz2
import hashlib
from copy import deepcopy
from inspect import getsource
import json
from pathlib import Path
import re

from tools.experiments.gb202.window238.assemble252 import initial_b
from tools.experiments.gb202.window238 import (
    assemble252, bindings, gateway, owner265, origin249, site252,
)


def packer(text):
    """Select the pinned controller's pure packaging functions, no operator entry."""
    selected = {"bound", "digest", "_literal", "_require_assertion", "verify_package_links",
                "_unique_pairs", "checked_stage", "expectation", "_ready_members",
                "_ready_archive", "Bundle"}
    tree = ast.parse(text)
    nodes = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef))
             and n.name in selected]
    if len(nodes) != len(selected) or {n.name for n in nodes} != selected:
        raise ValueError("unexpected controller packer")
    ns = dict(ast=ast, hashlib=hashlib, json=json, bz2=bz2, base64=base64, P=Path, re=re,
              STAGED=site252._literal(text, "STAGED"), GUEST=site252._literal(text, "GUEST"))
    exec(compile(ast.Module(nodes, []), "<offline packer>", "exec", dont_inherit=True), ns)
    return ns


_PREPARE = '''def prepare259(leg, generation, ids, previous, verified, restored, folder, recovered81):
    """One local construction. Inputs include neither a spend nor an authorization."""
    if leg != LEG259:
        raise ValueError("wrong template")
    if leg == ORDER259[0]:
        if any(v is not None for v in (previous, verified, restored)):
            raise ValueError("unexpected predecessor data")
        if leg == "B":
            cfg = initial_b(ORIGIN259, ids, generation)
        else:
            cfg = initial_a(ORIGIN259, ids, generation)
    else:
        if previous is None or ids != previous["physical_uuids"]:
            raise ValueError("worker placement changed")
        follow = after_b if leg == "A" else after_a
        cfg = follow(previous, generation, folder=folder, verified=verified,
                     restored=restored, recovered81=recovered81)
    bound = site252.rebind(FILES259, cfg, origin=ORIGIN259, previous=previous, order=ORDER259)
    if site252._literal(bound["release/job.py"], "CHECKS26") != checks(
            bound["release/job.py"], bound["release/one.py"]):
        raise ValueError("different request checks")
    ctl = packer(bound["controller.py"])
    files = {k: v.encode() for k, v in bound.items()}
    ctl["verify_package_links"](files)
    if ctl["expectation"](files) != cfg or ctl["bound"](cfg) != cfg["floor"]:
        raise ValueError("broken controller binding")
    return cfg, files, ctl
'''

def initial_a(origin, ids, generation):
    if (type(ids) is not list or len(ids) != 4 or len(set(ids)) != 4
            or {"worker_generation", "uuid", "generation252", "physical_uuids"}.intersection(origin)):
        raise ValueError("expected a fresh control and four distinct devices")
    return deepcopy(dict(origin, physical_uuids=ids, generation252=generation))


def after_a(previous, generation, *, folder, verified, restored, recovered81):
    """Keep the reconciled service snapshot. Introduce a new worker only now."""
    if (generation == previous["generation252"]
            or {"worker_generation", "uuid"}.intersection(previous)
            or verified["http"] != [200, 200, 401]
            or not all(verified[k] is True for k in ("ok", "released", "protections",
                                                     "missing", "independent"))
            or verified["final"]["open"] is not True):
        raise ValueError("expected a verified control return")
    result = recovered81(folder, verified, verified["final"], restored, deepcopy(previous))
    if {"worker_generation", "uuid", "generation252", "physical_uuids"}.intersection(result):
        raise ValueError("stale worker or device binding")
    return initial_b(result, list(previous["physical_uuids"]), generation)


def render(originals, sources, leg, origin, *, resume=False, order="BA"):
    """Render a leg *before* generating a fresh operation or worker identity."""
    if order not in ("AB", "BA") or leg not in ("A", "B"):
        raise ValueError("expected A or B")
    ctl = sources["controller.py"]
    expected = {"controller.py"} | {"release/" + n for n in
        (*site252._literal(ctl, "GUEST"), "common.inc", "stage.inc", "steps.inc")}
    if set(originals) != expected or set(sources) - expected != {"session81.py", "local_retire81.py"}:
        raise ValueError("incomplete or unexpected input")
    files = {name: sources[name] if name in sources else originals[name].decode()
             for name in sorted(expected)}
    prior = site252._literal(files[assemble252.JOB], "expected")
    if ("worker_generation" in prior) != (leg == "B"):
        raise ValueError("wrong job for leg")
    # Keep one implementation of the rebind and assembly routines. The helpers
    # run only on the local operator, never in the guest.
    site = getsource(site252)
    fields = site[site.index("_JOB, _STAGE, _POST ="):]
    parts = [
        "# Private paired build. No issuance, transport or model access.",
        "import ast,base64,bz2,hashlib,json,re",
        "from copy import deepcopy",
        "from hashlib import sha256",
        "from pathlib import Path",
        "from types import SimpleNamespace",
        f"ORDER259={order!r}", f"LEG259={leg!r}", f"ORIGIN259={origin!r}", f"FILES259={files!r}",
        f"gateway=SimpleNamespace(BASE_SHA256={gateway.BASE_SHA256!r},"
        f"RESULT_SHA256={gateway.RESULT_SHA256!r})",
        getsource(bindings._digest), getsource(bindings._link),
        "bindings=SimpleNamespace(_link=_link)",
        getsource(origin249._positive), getsource(origin249._wire),
        f"origin249=SimpleNamespace(_wire=_wire,_STAGE=set({sorted(origin249._STAGE)!r}))",
        fields, "site252=SimpleNamespace(rebind=rebind,_literal=_literal)",
        getsource(assemble252.initial_b), getsource(assemble252.after_b),
        getsource(initial_a), getsource(after_a), getsource(assemble252.checks), getsource(packer), _PREPARE,
    ]
    if resume:
        # Keep _monitor's original source pin and bind the actual operator
        # configuration before applying the fault-only diagnostic.
        if "worker.resume265" not in files[assemble252.JOB]:
            raise ValueError("missing resume instrumentation")
        parts[-1:] = [getsource(owner265.adapt), _PREPARE.replace(
            "    ctl = packer(bound",
            "    board, fault = 'release/board.py', 'release/first_fault.py'\n"
            "    bound[board], bound[fault] = adapt(bound[board], bound[fault])\n"
            "    ctl = packer(bound")]
    text = "\n".join(parts) + "\n"
    compile(text, "<private paired builder>", "exec", dont_inherit=True)
    return text
