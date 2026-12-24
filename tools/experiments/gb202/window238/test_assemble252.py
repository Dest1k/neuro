# SPDX-License-Identifier: MIT
"""Compile the two releases offline. Only the pinned pure packer is evaluated."""
import ast
import base64
import bz2
from hashlib import sha256
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import assemble252, origin249, pair249, site252
from test_site252 import ROOTS, SCALE, configs


def templates():
    def read(k):
        return Path(ROOTS[k]).read_text()

    def data(name):
        return json.loads((Path(SCALE) / name).read_bytes())

    p = Path(SCALE) / "return249"
    operator = dict(session_source=read("SESSION"), operator_source=read("OPERATOR"),
                    retire_source=read("RETIRE"),
                    gateway_bytes=Path(ROOTS["GATEWAY_SOURCE"]).read_bytes())
    timer = {arg: (p / name).read_bytes() for arg, name in
             (("guard","guard249.py"), ("alarm","alarm.py"), ("budget","window_budget.py"))}
    for leg, name in (("B", "b48"), ("A", "a42")):
        folder = Path(ROOTS["ARCHIVE"]) / name
        raw = {}
        for line in (folder / "release.sha256").read_text().splitlines():
            pin, path = line.split("  ")
            if path in raw or Path(path).is_absolute() or ".." in Path(path).parts:
                raise ValueError("invalid input manifest")
            raw[path] = (folder / path).read_bytes()
            if sha256(raw[path]).hexdigest() != pin:
                raise ValueError("archive mismatch")
        src = assemble252.sources(raw, leg, operator=operator, timer=timer)
        if leg == "B":
            prior = site252._literal(src[assemble252.JOB], "expected")
            origin = origin249.build(data("clear247/state.json"), data("clear247/bindings.json"),
                                     data("g03/closed.json"), data("g03/issue/clean.json"), prior,
                                     **data("return249/canonical.json")["data"])
            b, a = configs(origin, prior["physical_uuids"])
        cfg, previous = (b, None) if leg == "B" else (a, b)
        files, local = assemble252.release(raw, src, cfg, origin=origin, previous=previous)
        yield leg, cfg, files, local


def packer(text):
    # The controller hash has already been checked by window238.bundle.
    # No session, guest code, systemd or transport commands are executed.
    selected = {"digest", "_literal", "_require_assertion", "verify_package_links",
                "_unique_pairs", "checked_stage", "expectation", "_ready_members",
                "_ready_archive", "Bundle"}
    tree = ast.parse(text)
    nodes = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef))
             and n.name in selected]
    ns = dict(ast=ast, hashlib=hashlib, json=json, bz2=bz2, base64=base64, P=Path,
              STAGED=site252._literal(text, "STAGED"), GUEST=site252._literal(text, "GUEST"))
    exec(compile(ast.Module(nodes, []), "<offline packer>", "exec"), ns)
    return ns


def sizes(cfg, files):
    ctl = packer(files["controller.py"].decode())
    ctl["verify_package_links"](files)
    v = cfg["generation252"]
    package = ctl["Bundle"](files, "S26-T00-"+v[:12], "0"*64, "1"*64)
    assert package.cfg == cfg
    stage = package.code("stage")
    ctl["checked_stage"](stage, files, package.origin, cfg)
    ready = package.code("ready", identity=[1000000000, 1000000000000], previous=cfg["floor"])
    launch = package.code("launch", identity=[1000000000, 1000000000000],
                          stamp=10**16, previous=cfg["floor"])
    return [len(x.encode()) for x in (stage, ready, launch)]


@unittest.skipUnless(SCALE and all(ROOTS.values()), "provide sealed G03 and pair templates")
class Joined(unittest.TestCase):
    def test_roundtrip(self):
        paired = []
        for leg, cfg, files, local in templates():
            self.assertEqual(len(files), 20 if leg == "B" else 19)
            check = site252._literal(files[assemble252.JOB].decode(), "CHECKS26")
            paired.append((check, files["release/client.py"]))
            self.assertLess(max(sizes(cfg, files)), 60000)
            self.assertLess(max(map(len, files.values())), 131072)
            for k, v in {**files, **local}.items():
                compile(v, k, "exec", dont_inherit=True)
            for name in ("phases", "control_witness", "gateway_witness3"):
                content = files["release/"+name+".py"]
                self.assertIn(str(pair249.schedule(leg).total_s*10**9).encode(), content)
                self.assertNotIn(b"125_000_000_000", content)
            self.assertIn(b"guard_unit252", files["release/steps.inc"])
            self.assertIn(b"issue_end252", files["release/steps.inc"])
        self.assertEqual(*paired)
