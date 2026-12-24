# SPDX-License-Identifier: MIT
"""Exercise the pinned packer and return reconciliation without running a session."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import assemble252, builder259, origin249, pair249, session, site252
from tools.experiments.gb202.window238.builder259 import packer
from test_site252 import ROOTS, SCALE, configs


def recovery():
    ns = {}
    for key, pin, name in (("OPERATOR", session.OPERATOR_SHA256, "fresh_cfg"),
                           ("SESSION", session.SESSION_SHA256, "recovered81")):
        raw = Path(ROOTS[key]).read_bytes()
        if sha256(raw).hexdigest() != pin:
            raise ValueError("unrecognized return helper")
        node, = (n for n in ast.parse(raw).body if isinstance(n, ast.FunctionDef) and n.name == name)
        exec(compile(ast.Module([node], []), "<offline recovery>", "exec", optimize=0), ns)
    return ns["recovered81"]


def templates(check_builder=False, resume=False):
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
        src = assemble252.sources(raw, leg, operator=operator, timer=timer, resume=resume)
        if leg == "B":
            prior = site252._literal(src[assemble252.JOB], "expected")
            origin = origin249.build(data("clear247/state.json"), data("clear247/bindings.json"),
                                     data("g03/closed.json"), data("g03/issue/clean.json"), prior,
                                     **data("return249/canonical.json")["data"])
            ids = prior["physical_uuids"]
            ref_b, ref_a = configs(origin, ids)
            b = assemble252.initial_b(origin, ids, "5"*32)
            # Simulate one increment of stock generation after the verifier
            # returned, then a public request after the quiet observation.
            gate = dict(ref_a["floor"])
            del gate["open"]
            restored = dict(stock=ref_a["stock"], birth=ref_a["birth"], miner=b["miner"],
                            group=ref_a["group_end"], gate=gate)
            verified = dict(http=[200, 200, 401], ok=True, released=True, protections=True,
                            missing=True, final=ref_a["last_seen"], last83=ref_a["miner"],
                            state=dict(miner_generation=b["miner"], runtime_generation=b["runtime"]),
                            binding=dict(group=ref_a["group_end"],
                                         service=ref_a["services"]["srbminer-workload"]))
            a = assemble252.after_b(b, "6"*32, folder=None, verified=verified,
                                    restored=restored, recovered81=recovery())
            assert b == ref_b and a == ref_a and origin["services"] == ref_b["services"]
        cfg, previous = (b, None) if leg == "B" else (a, b)
        files, local = assemble252.release(raw, src, cfg, origin=origin, previous=previous)
        if check_builder:
            if resume:
                from tools.experiments.gb202.window238 import owner265
                keys = "release/board.py", "release/first_fault.py"
                changed = owner265.adapt(*(files[k].decode() for k in keys))
                files.update({k: v.encode() for k, v in zip(keys, changed)})
            text = builder259.render(raw, src, leg, origin, resume=resume)
            ns = {}
            exec(compile(text, "<local builder>", "exec", dont_inherit=True), ns)
            args = [leg, cfg["generation252"], ids, previous,
                    verified if leg == "A" else None, restored if leg == "A" else None,
                    None, recovery()]
            prepared, actual, ctl = ns["prepare259"](*args)
            assert actual == files and prepared == cfg and ns["ORIGIN259"] == origin
            assert ctl["bound"](prepared) == cfg["floor"]
            for idx, bad in ((0, "A" if leg == "B" else "B"), (1, "0"*32), (2, ids[::-1])):
                changed = args.copy()
                changed[idx] = bad
                try:
                    ns["prepare259"](*changed)
                except ValueError:
                    pass
                else:
                    raise AssertionError("bad leg, generation or placement")
        yield leg, cfg, files, local


def sizes(cfg, files):
    ctl = packer(files["controller.py"].decode())
    ctl["verify_package_links"](files)
    assert ctl["bound"](cfg) == cfg["floor"]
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
    def test_return_does_not_change_prior_evidence(self):
        source = Path(ROOTS["ARCHIVE"]) / "b48"
        def data(name):
            return json.loads((source / name).read_bytes())
        cfg = site252._literal((source / "release/job.py").read_text(), "expected")
        cfg["generation252"] = cfg["worker_generation"]
        row = data("retire/verify.json")["data"]
        restored = data("preserved/restored.json")
        original = deepcopy((cfg, row, restored))
        generation = "1" * 32 if cfg["generation252"] != "1"*32 else "2"*32
        args = dict(folder=None, verified=row, restored=restored, recovered81=recovery())
        control = assemble252.after_b(cfg, generation, **args)
        self.assertEqual(control["miner"], row["last83"])
        self.assertNotIn("worker_generation", control)
        self.assertNotIn("uuid", control)
        self.assertEqual(control["physical_uuids"], cfg["physical_uuids"])
        control["services"]["srbminer-workload"].clear()
        self.assertEqual((cfg, row, restored), original)
        with self.assertRaises(ValueError):
            assemble252.after_b(cfg, cfg["generation252"], **args)
        with self.assertRaises(ValueError):
            assemble252.after_b(cfg, generation, **dict(args, verified=dict(row, released=False)))

    def test_detached_preparation_matches_both_releases(self):
        self.assertEqual([leg for leg, *_ in templates(check_builder=True)], ["B", "A"])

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
