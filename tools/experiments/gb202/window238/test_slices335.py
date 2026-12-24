# SPDX-License-Identifier: MIT
"""Offline B64 differential checks. No process, device, timer or command entry."""
import ast
import copy
import csv
from dataclasses import dataclass, fields
from hashlib import sha256
import io
import json
import marshal
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import drain_observation
from tools.experiments.gb202.window238 import meter326, select336

CASE = os.environ.get("WINDOW238_SLICES335")
RESULT = "04746392acadca9f3ca5ae57eea0e1b507e7b102771cacee3d738a6f428ecfef"
TABLE = "c278e0767bd19ce8865fa1921c663cbb01f903112e3563dbf18c905120fd14f7"
EVIDENCE = "fd1aae1bceb1e426c8241a82d1134466c283da4ec9e2f4881eb8cb023d1510ed"
WORKER = "e7a493775a6da345296e4b9afd99d014dc6262f6d22d427328d9c5671a07a6ce"
CANDIDATE = "e902bd7575c64ba440111959e41feff68c1cbd9f5d7dbd4180e9b1a40232ae7d"
SOURCES = {
    "fleet_geometry": ("5aa76156220e44c32d3f38c5f189dd499a0f04fa07477bfabe4ce3d158f433c3",
                       "_PANELS FleetGeometry"),
    "bench_fleet_window": ("bef8fac04af0de472bc1e3bd27160554913a3b7d00da20a1109c3c387e463296",
                           "require"),
    "verify_fleet_window": ("dcfd63f01ca947186af40ceb895728f46a789f83ae6b1f9389b697ee327a3605",
                            "_progress"),
    "fleet_drain": (select336.READER_SHA256, "_ns _check _read_output _commands _record_bytes"),
    "bench_resident_loopback": ("6f50fc9b8031e70de66c74c7fe3fe41d3f00ad76ed3f44eb7c562149db05df53",
                                "_NIF1_TTL_NS _check_hold_ack _audit"),
}
KEYS = "0123"


def pinned(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("archive or helper changed")
    return data


def extract(source, symbols, ns):
    """Only take named definitions from the previously verified bytes."""
    wanted = set(symbols.split())
    tree = ast.parse(source)
    chosen = []
    for node in tree.body:
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = getattr(node.targets[0], "id", None)
        if name in wanted:
            chosen.append(node)
            wanted.remove(name)
    if wanted:
        raise ValueError("missing definitions")
    tree.body = chosen
    exec(compile(tree, "<verified offline functions>", "exec", dont_inherit=True), ns)


def span(fence, trace):
    # A model interval for an unrecorded cut. The first and last marks
    # are inside the outer fence, and the cut precedes the second mark.
    return fence[0] + trace[0][1], fence[1] - trace[-1][1] + trace[1][1]


class Inputs:
    """Supply immutable snapshots to _read_output, tracking every read."""
    def __init__(self, *snapshots):
        self.snapshots = snapshots
        self.reads = []

    def __truediv__(self, key):
        data = self.snapshots[min(len(self.reads)//4, len(self.snapshots)-1)][key]
        return Buffer(self, key, data)


class Buffer:
    def __init__(self, root, key, data):
        self.root, self.key, self.data = root, key, data

    def __truediv__(self, name):
        if name != "output":
            raise ValueError("unexpected path")
        return self

    def __hash__(self):
        return hash((self.root, self.key))

    def __eq__(self, other):
        return (self.root, self.key) == (other.root, other.key)

    def is_file(self):
        return True

    def is_symlink(self):
        return False

    def stat(self):
        return SimpleNamespace(st_size=len(self.data))

    def read_bytes(self):
        self.root.reads.append((self.key, self.data))
        return self.data


@unittest.skipUnless(CASE, "set WINDOW238_SLICES335 to the closed slices335 directory")
class Slices335(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        case = Path(CASE)
        b = case.parent / "b64"
        saved = b / "worker-preserved"
        cls.doc = json.loads(pinned(saved / "result.json", RESULT))
        if json.loads((b / "preserved/wstop.json").read_bytes())["sha256"] != RESULT:
            raise ValueError("wstop mismatch")
        cls.ev = json.loads(pinned(case / "evidence.json", EVIDENCE))
        cls.table = list(csv.DictReader(io.StringIO(pinned(case / "slices.tsv", TABLE).decode()),
                                        delimiter="\t"))
        cls.outputs = {k: pinned(saved / k / "output", cls.doc["output_sha256"][k]) for k in KEYS}
        reader = None
        ns = dict(dataclass=dataclass, fields=fields, __package__="tools", __name__=__name__)
        for name, (digest, symbols) in SOURCES.items():
            src = pinned(saved / "worker25" / (name + ".py"), digest).decode()
            if name == "verify_fleet_window":
                # Keep the verifier's ValueError distinct from the benchmark's
                # RuntimeError, even though both helpers are named require.
                verify_ns = {}
                helper = pinned(saved / "worker25/test_miner_loopback.py",
                                "09bbdcce66f45d3f6a73af15d6af1dce8638a9ebeae035422ecfe4aa53b10ed9")
                extract(helper, "require", verify_ns)
                extract(src, symbols, verify_ns)
                ns["_progress"] = verify_ns["_progress"]
            else:
                extract(src, symbols, ns)
            if name == "fleet_drain":
                reader = src
        cls.audit = SimpleNamespace(**ns)
        pinned(Path(drain_observation.__file__),
               "b4b47c3a2f13e5c1c0cb1db17a3972a15dc09d8ac23d18e52ff714933f9c6fc5")
        base = pinned(b / "preserved/worker25.py", WORKER).decode()
        variant = select336.worker(base, reader)
        if sha256(variant.encode()).hexdigest() != CANDIDATE:
            raise ValueError("candidate mismatch")
        cls.paths = []
        for code, extra in ((base, ""), (variant, " _MARKER service_input service_reader")):
            # Logical counters only. These coordinates have no elapsed-time meaning.
            ticks = SimpleNamespace(perf_counter_ns=iter(range(0, 1000000, 3)).__next__,
                                    thread_time_ns=iter(range(0, 1000000, 2)).__next__)
            env = dict(marshal=marshal, re=re, SimpleNamespace=SimpleNamespace, time=ticks)
            extract(code, "frozen extend refresh291 Meter326" + extra, env)
            cls.paths.append(SimpleNamespace(**env))

    def snapshots(self, i):
        _, _, rows = self.doc["audit326"][1][i]
        return tuple({str(r): self.outputs[str(r)][:row[n]] for r, row in enumerate(rows)}
                     for n in (2, 3))

    def test_inventory(self):
        expected = {("-", k, "full"): (0, len(self.outputs[k])) for k in KEYS}
        for e, _, entries in self.doc["audit326"][1]:
            for _, rank, p, s, *_ in entries:
                for part, offsets in [("P", (0, p)), ("S", (0, s)), ("tail", (p, s))]:
                    expected[str(e), str(rank), part] = offsets
        for row in self.table:
            key = row["rank"]
            start, end = expected.pop((row["epoch"], key, row["part"]))
            self.assertEqual((start, end), (int(row["start"]), int(row["end"])))
            raw = self.outputs[key][start:end]
            self.assertEqual(sha256(raw).hexdigest(), row["sha256"])
            self.assertEqual(len(raw), int(row["bytes"]))
            self.assertTrue(raw.endswith(b"\n") and row["ends_LF"] == "True")
            lines = raw.splitlines(keepends=True)
            tags = ("NPIPE", "NDRAIN", "NRESUME")
            counts = {tag: sum(tag.encode() in line for line in lines) for tag in tags}
            control = [line for line in lines if any(tag.encode() in line for tag in tags)]
            self.assertEqual(select336.service_input(raw), b"".join(control))
            progress = sum(line.startswith(b"NPROG1 ") for line in lines)
            counts.update(lines=len(lines), NPROG1=progress, any_control=len(control),
                          other=len(lines)-progress-len(control))
            self.assertEqual(counts, {k: int(row[k]) for k in counts})
        self.assertFalse(expected)

    def test_ack_offsets(self):
        doc = self.doc
        for i, request in enumerate((doc["phases"][2], doc["second"])):
            frame = doc["frames"][request["frame"]]
            self.assertEqual(request["frame"], 1264+i)
            latest = (doc if i == 0 else request)["handoff_perf_ns"]
            for key, rec in request["reads"].items():
                seq = frame["sequences"][key]
                self.assertEqual(seq, 1266+i)
                ack = self.ev["epochs"][i]["ranks"][int(key)]["ACK"]
                self.assertEqual(ack["line_sha256"], rec["line_sha256"])
                self.assertEqual(ack["end"], rec["end_offset"])
                sources = [self.outputs] + [stage for j in range(i, 2) for stage in self.snapshots(j)]
                for source in sources:
                    self.assertEqual(drain_observation.checked_read(
                        source[key], rec, seq, max(rec["ack_ns"], frame["end_ns"]), latest),
                        rec["read_ns"])

    def sample(self, i, edge):
        epoch, spans, counts = self.doc["audit326"][1][i]
        f = self.doc["probe288"]["fences"][i]
        pause = span(f["pause"][7:9], spans[0])
        still = span(f["still"][4:6], spans[1])
        self.assertLessEqual(pause[0], pause[1])
        self.assertLess(pause[1], still[0])
        self.assertLessEqual(still[0], still[1])
        doc = {k: copy.deepcopy(self.doc[k]) for k in
               ("devices", "observe_drain", "drain_generations", "K", "rows", "cols",
                "tile_cols", "tile_rows", "panel_mode")}
        doc["frames"] = copy.deepcopy(self.doc["frames"][:1265+i])
        self.assertEqual(doc["frames"][-1]["epoch"], epoch)
        doc["phases"] = []
        for item in self.doc["phases"][:3]:
            phase = {k: copy.deepcopy(item[k]) for k in ("name", "frame", "last_ns",
                     "request_in_ns", "reads") if k in item}
            doc["phases"].append(dict(phase, workers={}))
        doc["phases"][-1]["last_ns"] = pause[edge]
        return doc, still[edge], counts

    def evaluate(self, env, source, p, s, end, extra=None):
        doc = copy.deepcopy(source)
        first = Inputs(p)
        second = Inputs(s, s if extra is None else extra)
        capture = {}
        meter = env.Meter326(doc["frames"][-1]["epoch"])
        decision = "pause"
        error = None
        before = None
        seal = None
        try:
            meter.start()
            meter.view(self.audit)._audit(first, doc, capture=capture)
            seal = meter.call(6, env.frozen, doc)
            meter.mark(-1)
            before = copy.deepcopy(doc)
            decision = "still"
            meter.start()
            decision = env.refresh291(second, doc, end, (seal, capture), meter.view(self.audit), meter)
            meter.mark(-1)
        except (RuntimeError, ValueError) as exc:
            error = (type(exc).__name__, str(exc))
        return dict(decision=decision, error=error, before=before, after=doc, seal=seal,
                    capture=capture, first=first.reads, second=second.reads, rows=meter.rows,
                    tags=[[m[0] for m in phase] for phase in meter.spans])

    def both(self, *args):
        control, candidate = [self.evaluate(env, *args) for env in self.paths]
        for field in control:
            # Never include raw output in the failure message.
            self.assertTrue(control[field] == candidate[field], "mismatch in " + field)
        return candidate

    def test_audit_and_extension(self):
        for i in range(2):
            p, s = self.snapshots(i)
            for edge in (0, 1):
                source, end, counts = self.sample(i, edge)
                result = self.both(source, p, s, end)
                self.assertIsNone(result["error"])
                self.assertIs(result["decision"], True)
                self.assertEqual(result["tags"], [meter326.PAUSE, meter326.STILL])
                self.assertEqual(result["rows"], counts)
                self.assertTrue(result["first"] == list(p.items()))
                self.assertTrue(result["second"] == list(s.items()))
                expected = copy.deepcopy(result["before"])
                expected["phases"][-1]["last_ns"] = end
                self.assertTrue(result["after"] == expected)
                cut = source["phases"][-1]["last_ns"]
                for key in KEYS:
                    prefix, last, pending = result["capture"][key]
                    self.assertTrue(prefix == p[key])
                    progress = [tuple(map(int, line.split()[1:])) for line in p[key].splitlines()
                                if line.startswith(b"NPROG1 ")]
                    self.assertEqual(last, max(row[0] for row in progress if row[0] < cut))
                    self.assertEqual(pending, [row for row in progress if row[0] >= cut])
                    self.assertEqual(len(pending), int(key in "23"))
                    self.assertEqual(len(s[key])-len(prefix), 74 if key in "01" else 37)
                    self.assertEqual(counts[int(key)][-1], 2)

    def test_progress_exception_owner(self):
        for i in range(2):
            p, s = self.snapshots(i)
            source, end, _ = self.sample(i, 0)
            p["0"] += b"NPROG1 0 0 0\n"
            self.assertEqual(self.both(source, p, s, end)["error"],
                             ("ValueError", "non-monotonic progress"))

    def test_malformed_and_rewritten(self):
        for i in range(2):
            p, s = self.snapshots(i)
            source, end, _ = self.sample(i, 0)
            for bad in (b"xxNDRAIN", b"\x00NPIPE\n", b"xxNRESUME1 2\n", b"NPROG1 bad\n"):
                for stage in ("pause", "still"):
                    with self.subTest(epoch=i+1, marker=bad, stage=stage):
                        x, y = p.copy(), s.copy()
                        target = x if stage == "pause" else y
                        target["2"] += bad
                        result = self.both(source, x, y, end)
                        self.assertEqual(result["decision"], stage)
                        self.assertIsNotNone(result["error"])

            # The strict prefix comparison must use the full bytes even if
            # the service projection and every semantic field are unchanged.
            y = s.copy()
            y["0"] = y["0"].replace(b"NPROG1 ", b"NPROG1  ", 1)
            self.assertEqual(select336.service_input(y["0"]), select336.service_input(p["0"]))
            self.assertEqual(self.both(source, p, y, end)["error"],
                             ("ValueError", "rewritten body evidence"))
            y = s.copy()
            y["0"] += b"fixture A\n"
            z = y.copy()
            z["0"] = s["0"] + b"fixture B\n"
            self.assertTrue(z["0"].startswith(p["0"]) and not z["0"].startswith(y["0"]))
            self.assertEqual(select336.service_input(z["0"]), select336.service_input(y["0"]))
            for unchanged in (y, z):
                replay = self.both(source, p, unchanged, end)
                self.assertIsNone(replay["error"])
                self.assertIs(replay["decision"], False)
                self.assertEqual(len(replay["second"]), 8)
            replay = self.both(source, p, y, end, z)
            self.assertEqual(replay["error"], ("ValueError", "rewritten replay evidence"))


if __name__ == "__main__":
    unittest.main()
