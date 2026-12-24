# SPDX-License-Identifier: MIT
"""Compile copies and inspect literals only. Never load guest or operator code."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import bindings, bundle, gateway, origin249, pair249, site252

ROOTS = {k: os.getenv("WINDOW238_" + k) for k in
         ("ARCHIVE", "SESSION", "OPERATOR", "RETIRE", "GATEWAY_SOURCE")}
SCALE = os.getenv("CLEAR247_SCALE")
JOB, STAGE, POST = "release/job.py", "release/stage.inc", "release/post.py"
POST_LINK = "assert __debug__ and src.resolve()==src and hashlib.sha256(src.read_bytes()).hexdigest()=="


def literal(src, key):
    node, = (n for n in ast.parse(src).body if isinstance(n, ast.Assign)
             and getattr(n.targets[0], "id", None) == key)
    return ast.literal_eval(node.value)


def configs(origin, ids):
    # Synthetic worker and post-B return. The later open sample is serving a
    # new public request. Only the earlier reconciled floor must be quiet.
    b = dict(deepcopy(origin), physical_uuids=ids, uuid=ids[0],
             worker_generation="5"*32, generation252="5"*32)
    # A no-window recovery can advance counters while keeping the old quiet
    # floor. Simulate delivery of any earlier accepted work before this pair.
    f = origin["last_seen"]
    floor = dict(f, revision=f["revision"]+2, admitted=f["admitted"]+2,
                 completed=f["admitted"]-f["unknown"]+2, at=f["at"]+100,
                 active=0, pending=0)
    a = dict(deepcopy(origin), physical_uuids=ids, generation252="6"*32, floor=floor,
             last_seen=dict(floor, at=floor["at"]+1, admitted=floor["admitted"]+1, active=1),
             reconciled=(origin["PROXY"], origin["APPGEN"], floor["at"], floor["unknown"]),
             birth=b["birth"]+1, stock=b["stock"]+1, miner=b["miner"]+1,
             group_end=[b["group_end"][0], b["group_end"][1]+1])
    a["services"]["srbminer-workload"]["MainPID"] = str(a["stock"]+1)
    return b, a


def synthetic():
    floor = dict(open=True, interval=None, pid=5, generation="e"*32, revision=2, at=10,
                 admitted=3, completed=3, unknown=0, pending=0, active=0, refused=1)
    origin = dict(APPGEN=floor["generation"], PROXY=5, app_hash=gateway.RESULT_SHA256,
                  boot="guest", file=[1, 2], group_end=[1, 3], instance="server", profile="profiles",
                  services={"srbminer-workload": {"MainPID": "10"}}, stock=11, birth=15, miner=7,
                  floor=floor, last_seen=floor.copy(), reconciled=(5, floor["generation"], 10, 0),
                  wire=[100, "1"*64], template=[148, "2"*64])
    b, a = configs(origin, ["g0", "g1", "g2", "g3"])
    def source(cfg):
        old = dict(cfg, app_hash=gateway.BASE_SHA256, APPGEN="f"*32, PROXY=4,
                   wire=[70, "3"*64], template=[118, "4"*64])
        del old["generation252"]
        if "worker_generation" in old:
            old["worker_generation"] = "9"*32
        job = (f"NEW={old['app_hash']!r}\nexpected={old!r}\n"
               + "assert len(data)==expected['template'][0]\n"*3)
        return {JOB: job, POST: POST_LINK + repr(sha256(job.encode()).hexdigest()) + "\n",
                STAGE: "expect=" + repr({k: old[k] for k in sorted(origin249._STAGE)}) + "\n",
                "release/client.py": "continuous_usage_stats=True\n"}
    return origin, b, a, source(b), source(a)


class Site(unittest.TestCase):
    def check_pair(self, origin, b, a, first, second):
        for cfg, previous, src in ((b, None, first), (a, b, second)):
            initial = dict(src)
            full = "release/board.py" in src
            bind = site252.rebind if full else site252._rebind_job
            out = bind(src, cfg, origin=origin, previous=previous)
            self.assertTrue(src == initial)
            self.assertTrue(literal(out[JOB], "NEW") == gateway.RESULT_SHA256)
            self.assertTrue(literal(out[JOB], "expected") == cfg)
            self.assertTrue(literal(out[STAGE], "expect") == {k: cfg[k] for k in origin249._STAGE})
            changed = {JOB, STAGE, POST}
            if full:
                changed.add("release/board.py")
            self.assertEqual({k for k in out if out[k] != src[k]}, changed)
            self.assertTrue(POST_LINK + repr(sha256(out[JOB].encode()).hexdigest()) in out[POST])
            with self.assertRaises(ValueError):
                bind(out, cfg, origin=origin, previous=previous)

    def test_no_window_retains_floor_and_advances_last_seen(self):
        origin, _, _, first, second = synthetic()
        origin["last_seen"].update(at=400, admitted=49, completed=49, refused=2)
        b, a = configs(origin, ["g0", "g1", "g2", "g3"])
        self.assertEqual(b["floor"]["admitted"], 3)
        self.assertEqual(a["floor"]["completed"], 51)
        self.check_pair(origin, b, a, first, second)
        regressed = dict(a, floor=dict(a["floor"], admitted=4, completed=4))
        with self.assertRaises(ValueError):
            site252._rebind_job(second, regressed, origin=origin, previous=b)

    def test_return_and_links(self):
        self.check_pair(*synthetic())

    def test_reject_stale_generation_or_mixed_sources(self):
        origin, b, a, first, second = synthetic()
        for bad in (dict(b, worker_generation="f"*32),
                    dict(b, generation252="0"*32, worker_generation="0"*32),
                    dict(b, generation252="9"*32, worker_generation="9"*32),
                    dict(b, APPGEN="f"*32), dict(b, app_hash=gateway.BASE_SHA256)):
            with self.assertRaises(ValueError):
                site252._rebind_job(first, bad, origin=origin)
        with self.assertRaises(ValueError):
            site252._rebind_job(first, b, origin={k: v for k, v in origin.items() if k != "floor"})
        for src in (first | {JOB: first[JOB]+"\n"}, first | {STAGE: first[STAGE]*2},
                    first | {POST: first[POST]*2}, first | {"release/client.py": ""}):
            with self.assertRaises(ValueError):
                site252._rebind_job(src, b, origin=origin)
        for bad in (dict(a, generation252=b["generation252"]), dict(a, APPGEN="d"*32),
                    dict(a, **origin), dict(a, last_seen=dict(a["last_seen"], pid=4)),
                    dict(a, last_seen=dict(a["last_seen"], refused=0)), dict(a, wire=b["template"]),
                    dict(a, floor=dict(a["floor"], revision=2)), dict(a, miner=6),
                    dict(a, reconciled=b["reconciled"]),
                    dict(a, reconciled=(*a["reconciled"][:3], False))):
            with self.assertRaises(ValueError):
                site252._rebind_job(second, bad, origin=origin, previous=b)
        with self.assertRaises(ValueError):
            site252._rebind_job(second, a, origin=origin)
        with self.assertRaises(ValueError):
            site252._rebind_job(second, a, origin=origin, previous=dict(b, generation252="8"*32))

    @unittest.skipUnless(SCALE and all(ROOTS.values()), "provide G03 and pair source snapshots")
    def test_archived_templates(self):
        def read(k):
            return Path(ROOTS[k]).read_text()
        def data(name):
            return json.loads((Path(SCALE) / name).read_bytes())
        sources = []
        for leg, case in (("B", "b48"), ("A", "a42")):
            root = Path(ROOTS["ARCHIVE"]) / case
            before = {k: (root / k).read_bytes().decode() for k in bindings.REQUIRED}
            built, _ = bundle.build(pair249.schedule(leg), before, session_source=read("SESSION"),
                                    operator_source=read("OPERATOR"), retire_source=read("RETIRE"),
                                    gateway_bytes=Path(ROOTS["GATEWAY_SOURCE"]).read_bytes())
            src = pair249.configure_request(built, (root / "release/client.py").read_bytes())
            # The operator's independent timer is integrated separately. Ensure
            # any preceding job edit must carry an updated post checksum.
            job = src[JOB] + "\n# isolated test insertion\n"
            src[POST] = bindings._link(src[POST], POST_LINK, src[JOB], job)
            src[JOB] = job
            src["release/board.py"] = (root / "release/board.py").read_text()
            sources.append(src)
        prior = literal(sources[0][JOB], "expected")
        pins = data("return249/canonical.json")["data"]
        self.assertEqual([pins[k][0] for k in ("wire", "template")], [2930, 2978])
        origin = origin249.build(data("clear247/state.json"), data("clear247/bindings.json"),
                                 data("g03/closed.json"), data("g03/issue/clean.json"), prior, **pins)
        self.check_pair(origin, *configs(origin, prior["physical_uuids"]), *sources)


if __name__ == "__main__":
    unittest.main()
