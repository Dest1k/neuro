"""Synthetic counters only. No service, GPU, clock reads, traces or requests."""

import json
import sys
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fleet_qualification import qualify_window
from fleet_rank_coverage import prepare, prepare_linked
from fleet_server_evidence import _errors, calls_sha256

if __package__:
    from . import test_fleet_id_join as ids
    from . import test_fleet_server_evidence as server
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_fleet_id_join as ids
    import test_fleet_server_evidence as server


def check(ok, name):
    if not ok:
        raise AssertionError(name)


NAMES = ("gateway", "engine", "rank0", "rank1", "rank2", "rank3")
CUTS = (100, 300, 700, 1000)
BASE = ("errors", "oom", "preemptions")


def fixture(run="synthetic-A"):
    plan = {"run": run, "first_ns": CUTS[0], "last_ns": CUTS[-1], "owners": {}}
    docs = {}
    for i, name in enumerate(NAMES):
        tp = i - 2
        fields = BASE + (("cuda_oom",) if tp >= 0 else ())
        owner = {
            "scope": "worker" if tp >= 0 else name,
            "producer": name + "-source",
            "auditor": name + "-witness",
            "incarnation": name + "-instance",
            "generation": "generation-a",
            "channels": {k: name + "-" + k for k in fields},
        }
        if tp >= 0:
            owner.update(group="example-tp", tp=tp, device="card-" + str(tp))
        plan["owners"][name] = owner

        def tag(seq, issuer, owner=owner, i=i):
            return {
                "run": run,
                "owner": deepcopy(owner),
                "seq": 50 * (i + 1) + seq,
                "issuer": owner[issuer],
            }

        base = {k: 10 * (i + 1) + pos for pos, k in enumerate(fields)}
        docs[name] = {
            "opening": dict(**tag(0, "producer"), at_ns=CUTS[0], totals=dict(base)),
            "closing": dict(**tag(4, "producer"), at_ns=CUTS[-1], totals=dict(base)),
            "audit": [
                dict(
                    **tag(j + 1, "auditor"),
                    left_ns=l,
                    right_ns=r,
                    complete=True,
                    dropped=0,
                    resets=0,
                    restarts=0,
                    increments=dict.fromkeys(fields, 0),
                )
                for j, (l, r) in enumerate(pairwise(CUTS))
            ],
        }
    return plan, docs


def encode(docs):
    return {
        name: {
            part: json.dumps(v, sort_keys=True, separators=(",", ":")).encode()
            for part, v in d.items()
        }
        for name, d in docs.items()
    }


def pin(raw):
    return {
        name: {k: sha256(v).hexdigest() for k, v in d.items()}
        for name, d in raw.items()
    }


def sample():
    p, d = fixture()
    # Independent stated endpoints and witness increments. Middle span is a pause.
    d["gateway"]["closing"]["totals"]["errors"] = 11
    d["gateway"]["audit"][1]["increments"]["errors"] = 1
    d["rank2"]["closing"]["totals"]["cuda_oom"] = 55
    d["rank2"]["audit"][2]["increments"]["cuda_oom"] = 2
    raw = encode(d)
    pins = pin(raw)
    out = prepare(p, raw, pins)
    check(out["totals"] == {"errors": 1, "oom": 2, "preemptions": 0}, "sample totals")
    return {"synthetic": True, "plan": p, "records": d, "pins": pins, "result": out}


def run_matrix():
    accepted, rejected = [], []

    def valid(label, p, d, expected):
        raw = encode(d)
        out = prepare(p, raw, pin(raw))
        check(out["status"] == "coverage_only" and out["totals"] == expected, label)
        check(_errors(out["coverage"], 100, 1000) == expected, label)
        for name in NAMES:
            for k, n in d[name]["closing"]["totals"].items():
                check(
                    out["coverage"][name][k] == n - d[name]["opening"]["totals"][k],
                    label,
                )
        accepted.append(label)
        return out

    def reject(label, p, d, *, raw=None, pins=None):
        raw = encode(d) if raw is None else raw
        got = prepare(p, raw, pin(raw) if pins is None else pins)
        check(got == {"status": "server_evidence_missing"}, label)
        rejected.append(label)

    clean = valid("clean-nonzero-bases", *fixture(), dict.fromkeys(BASE, 0))
    for name in NAMES:
        keys = fixture()[1][name]["opening"]["totals"]
        for field in keys:
            p, d = fixture()
            d[name]["audit"][1]["increments"][field] = 2
            d[name]["closing"]["totals"][field] += 2
            expected = dict.fromkeys(BASE, 0)
            expected["oom" if field == "cuda_oom" else field] = 2
            valid("pause-" + name + "-" + field, p, d, expected)
    p, d = fixture()
    d["engine"]["audit"][0]["increments"]["preemptions"] = 3
    d["engine"]["closing"]["totals"]["preemptions"] += 3
    d["rank3"]["audit"][2]["increments"]["oom"] = 1
    d["rank3"]["audit"][2]["increments"]["cuda_oom"] = 1
    d["rank3"]["closing"]["totals"].update(oom=62, cuda_oom=64)
    mixed = valid("cross-channel-sums", p, d, {"errors": 0, "oom": 2, "preemptions": 3})
    example = sample()
    raw = encode(example["records"])
    check(
        prepare(example["plan"], raw, example["pins"]) == example["result"],
        "example replay",
    )

    for name in NAMES:
        p, d = fixture()
        del d[name]
        reject("lost-" + name, p, d)
        for part in ("opening", "audit", "closing"):
            p, d = fixture()
            pins = pin(encode(d))
            pins[name][part] = "f" * 64
            reject("wrong-pin-" + name + "-" + part, p, d, pins=pins)
            d[name][part] = fixture("synthetic-B")[1][name][part]
            reject("wrong-run-" + name + "-" + part, p, d)
        for field in fixture()[1][name]["opening"]["totals"]:
            for part in ("opening", "audit", "closing"):
                p, d = fixture()
                record = d[name][part]
                values = (
                    record[1]["increments"] if part == "audit" else record["totals"]
                )
                del values[field]
                reject("unknown-" + name + "-" + part + "-" + field, p, d)

    for label, path, value in (
        ("opening-off", "opening.at_ns", 99),
        ("closing-off", "closing.at_ns", 1001),
        ("left-hole", "audit.0.left_ns", 101),
        ("right-hole", "audit.2.right_ns", 999),
        ("gap-inside-pause", "audit.1.left_ns", 301),
        ("overlap", "audit.2.left_ns", 699),
        ("empty-span", "audit.1.right_ns", 300),
        ("seq-gap", "audit.1.seq", 999),
        ("duplicate-seq", "audit.1.seq", 201),
        ("bad-final-seq", "closing.seq", 205),
        ("restart", "closing.owner.incarnation", "another-worker"),
        ("temporary-restart", "audit.1.restarts", 1),
        ("counter-generation", "audit.1.owner.generation", "generation-b"),
        ("reset-same-end", "audit.1.resets", 1),
        ("drop", "audit.1.dropped", 1),
        ("incomplete", "audit.1.complete", False),
        ("nonbool", "audit.1.complete", 1),
        ("self-attested", "audit.1.issuer", "rank1-source"),
        ("wrong-worker", "audit.1.owner.tp", 0),
        ("bool-rank", "closing.owner.tp", True),
        ("aggregate", "closing.owner.scope", "engine"),
        (
            "aggregate-channel",
            "opening.owner.channels.preemptions",
            "engine-preemptions",
        ),
        ("partial-change", "audit.1.increments.errors", 1),
        ("unexplained-growth", "closing.totals.errors", 45),
        ("falling-counter", "closing.totals.errors", 39),
        ("bool-counter", "audit.1.increments.oom", False),
        ("negative", "audit.1.increments.oom", -1),
        ("float", "closing.totals.cuda_oom", 43.0),
        ("overflow", "opening.totals.preemptions", 2**63),
    ):
        p, d = fixture()
        obj = d["rank1"]
        *parts, key = path.split(".")
        for part in parts:
            obj = obj[int(part) if isinstance(obj, list) else part]
        obj[key] = value
        reject(label, p, d)
    p, d = fixture()
    del d["rank0"]["audit"][1]
    reject("removed-pause", p, d)
    p, d = fixture()
    d["gateway"]["audit"] = []
    reject("endpoints-only", p, d)
    p, d = fixture()
    d["rank2"]["audit"][1].update(resets=1)
    d["rank2"]["audit"][1]["increments"]["cuda_oom"] = 2
    d["rank2"]["closing"]["totals"]["cuda_oom"] = 55
    reject("reset-even-after-recovery-to-higher-value", p, d)
    p, d = fixture()
    d["rank3"] = deepcopy(d["rank2"])
    reject("copied-rank", p, d)
    p, d = fixture()
    d["rank0"], d["rank1"] = d["rank1"], d["rank0"]
    reject("swapped-ranks", p, d)
    for key, value in (
        ("scope", "engine"),
        ("group", "other-group"),
        ("device", "card-2"),
        ("tp", 2),
        ("incarnation", "rank2-instance"),
        ("producer", "rank2-source"),
    ):
        p, d = fixture()
        for owner in [p["owners"]["rank0"]] + [
            r["owner"]
            for r in (
                d["rank0"]["opening"],
                *d["rank0"]["audit"],
                d["rank0"]["closing"],
            )
        ]:
            owner[key] = value
        reject("bad-roster-" + key, p, d)
    p, d = fixture()
    for role in NAMES[2:]:
        for owner in [p["owners"][role]] + [
            r["owner"]
            for r in (d[role]["opening"], *d[role]["audit"], d[role]["closing"])
        ]:
            owner["channels"]["preemptions"] = "engine-preemptions"
    reject("one-shared-channel-despite-four-workers", p, d)
    p, d = fixture()
    raw = encode(d)
    raw["engine"]["opening"] = b'{"seq":100,' + raw["engine"]["opening"][1:]
    reject("duplicate-json", p, d, raw=raw)
    p["last_ns"] = p["first_ns"]
    reject("empty-window", p, d)
    check(len(set(accepted + rejected)) == len(accepted + rejected), "test names")
    return {
        "synthetic": True,
        "clean": clean,
        "mixed": mixed,
        "full": accepted,
        "missing": rejected,
        "totals": {
            "coverage_only": len(accepted),
            "server_evidence_missing": len(rejected),
        },
    }


def linked_window(index=6, slot=1):
    """Combine existing synthetic windows. The middle span is between two calls."""
    report, clock, capture, identity, events = ids.linked(index, slot)
    v1 = server.correlate(report)
    del v1["coverage"]
    # Use one set of synthetic identities and timestamps across both fixtures.
    by_external = {
        e["external_id"]: e["engine_id"] for e in ids.events(events, "registered")
    }
    for proxy, engine in zip(v1["proxy"], v1["engine"], strict=True):
        rid = proxy["request_id"]
        engine["engine_id"] = proxy["engine_id"] = by_external["chatcmpl-" + rid]
        if rid == clock["stream"]["request_id"]:
            capture["proxy"]["received_ns"] = proxy["received_ns"]
            capture["control"]["admitted_ns"] = engine["accepted_ns"]
            capture["engine"]["accepted_ns"] = engine["accepted_ns"]
    ids.timeline.seal(report, clock, capture)
    plan, docs = fixture(identity["run"])
    left = max(r["done_ns"] for r in report["calls"][3]["batch"])
    right = report["calls"][4]["batch"][0]["request_in_ns"]
    cuts = (v1["first_ns"], left, right, v1["last_ns"])
    plan.update(first_ns=cuts[0], last_ns=cuts[-1])
    for name, doc in docs.items():
        owner = plan["owners"][name]
        owner["domain"] = deepcopy(clock["domain"])
        if name in ("gateway", "engine"):
            owner["incarnation"] = clock["sources"][name]["process"]["incarnation"]
        doc["opening"]["at_ns"], doc["closing"]["at_ns"] = cuts[0], cuts[-1]
        for span, a, b in zip(doc["audit"], cuts[:-1], cuts[1:], strict=True):
            span.update(left_ns=a, right_ns=b)
        for record in (doc["opening"], *doc["audit"], doc["closing"]):
            record["owner"] = deepcopy(owner)
    raw = ids.encode(events)
    args = {
        "report": report,
        "plan_bytes": ids.wire(clock),
        "capture_bytes": ids.wire(capture),
        "identity_plan": identity,
        "captures": raw,
        "pins": ids.seal(raw),
    }
    args.update(
        plan_pin=ids.timeline.digest(args["plan_bytes"]),
        capture_pin=ids.timeline.digest(args["capture_bytes"]),
    )
    manifest = {"plan": plan, "calls_sha256": v1["calls_sha256"]}
    return args, manifest, docs, v1


def seal_coverage(manifest, docs):
    records = encode(docs)
    raw = ids.wire(dict(manifest, pins=pin(records)))
    return {
        "records": records,
        "coverage_bytes": raw,
        "coverage_pin": ids.timeline.digest(raw),
    }


def change_owner(plan, docs, name, **updates):
    plan["owners"][name].update(updates)
    doc = docs[name]
    for record in (doc["opening"], *doc["audit"], doc["closing"]):
        record["owner"].update(updates)


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.missing = {"status": "server_evidence_missing"}

    def test_source_matrix(self):
        self.assertEqual(
            run_matrix()["totals"],
            {"coverage_only": 24, "server_evidence_missing": 151},
        )
        self.assertEqual(
            sample()["result"]["totals"], {"errors": 1, "oom": 2, "preemptions": 0}
        )

    def test_one_auditor_for_two_ranks(self):
        plan, docs = fixture()
        change_owner(plan, docs, "rank1", auditor="rank2-witness")
        for span in docs["rank1"]["audit"]:
            span["issuer"] = "rank2-witness"
        raw = encode(docs)
        self.assertEqual(prepare(plan, raw, pin(raw)), self.missing)

    def test_same_bounds_are_not_a_window_identity(self):
        a, b = fixture("run-1"), fixture("run-2")

        def projection(pair):
            raw = encode(pair[1])
            return prepare(pair[0], raw, pin(raw))

        self.assertEqual(projection(a), projection(b))
        args, manifest, docs, _ = linked_window()
        manifest["plan"]["run"] = "run-2"
        for doc in docs.values():
            for record in (doc["opening"], *doc["audit"], doc["closing"]):
                record["run"] = "run-2"
        self.assertEqual(
            prepare_linked(**args, **seal_coverage(manifest, docs)), self.missing
        )

    def test_all_controlled_slots(self):
        for index, slot in ((4, 0), (5, 0), (6, 0), (6, 1)):
            with self.subTest(index=index, slot=slot):
                args, manifest, docs, _ = linked_window(index, slot)
                payload = seal_coverage(manifest, docs)
                snapshot = deepcopy((args, payload))
                out = prepare_linked(**args, **payload)
                self.assertEqual(out["status"], "coverage_only")
                self.assertEqual(out["totals"], dict.fromkeys(BASE, 0))
                self.assertEqual(
                    out["binding"],
                    {
                        "run": args["identity_plan"]["run"],
                        "calls_sha256": calls_sha256(args["report"]["calls"]),
                        "manifest_sha256": payload["coverage_pin"],
                    },
                )
                self.assertEqual((args, payload), snapshot)

    def test_crossed_sources_even_after_resealing(self):
        for role in NAMES:
            for field in ("boot", "ns_inode", "monotonic_offset_ns"):
                with self.subTest(role=role, field=field):
                    args, manifest, docs, _ = linked_window()
                    plan = manifest["plan"]
                    domain = deepcopy(plan["owners"][role]["domain"])
                    domain[field] = {
                        "boot": "b" * 32,
                        "ns_inode": 99,
                        "monotonic_offset_ns": False,
                    }[field]
                    change_owner(plan, docs, role, domain=domain)
                    self.assertEqual(
                        prepare_linked(**args, **seal_coverage(manifest, docs)),
                        self.missing,
                    )
        for role in ("gateway", "engine"):
            args, manifest, docs, _ = linked_window()
            change_owner(manifest["plan"], docs, role, incarnation="new-process")
            self.assertEqual(
                prepare_linked(**args, **seal_coverage(manifest, docs)), self.missing
            )

    def test_tp_workers_cannot_reuse_timing_processes(self):
        for name in NAMES[2:]:
            for role in ("gate", "client", "controller", "gateway", "engine"):
                with self.subTest(worker=name, role=role):
                    args, manifest, docs, _ = linked_window()
                    clock = json.loads(args["plan_bytes"])
                    incarnation = clock["sources"][role]["process"]["incarnation"]
                    change_owner(manifest["plan"], docs, name, incarnation=incarnation)
                    self.assertEqual(
                        prepare_linked(**args, **seal_coverage(manifest, docs)),
                        self.missing,
                    )

    def test_client_can_still_share_the_gate_process(self):
        args, manifest, docs, _ = linked_window()
        clock, capture = (
            json.loads(args["plan_bytes"]),
            json.loads(args["capture_bytes"]),
        )
        clock["sources"]["client"] = deepcopy(clock["sources"]["gate"])
        ids.timeline.seal(args["report"], clock, capture)
        for key, obj in (("plan", clock), ("capture", capture)):
            raw = ids.wire(obj)
            args[key + "_bytes"] = raw
            args[key + "_pin"] = ids.timeline.digest(raw)
        out = prepare_linked(**args, **seal_coverage(manifest, docs))
        self.assertEqual(out["status"], "coverage_only")

    def test_plan_and_manifest_binding(self):
        args, manifest, docs, _ = linked_window()
        sealed = seal_coverage(manifest, docs)
        for key in ("coverage_pin", "plan_pin", "capture_pin"):
            case = dict(args, **sealed)
            case[key] = "0" * 64
            self.assertEqual(prepare_linked(**case), self.missing)
        # Re-seal a valid capture from another set of calls.
        other = dict(manifest, calls_sha256="b" * 64)
        self.assertEqual(
            prepare_linked(**args, **seal_coverage(other, docs)), self.missing
        )
        for side, part, endpoint, delta in (
            ("first_ns", "opening", "left_ns", 1),
            ("last_ns", "closing", "right_ns", -1),
        ):
            plan, adjusted = deepcopy((manifest, docs))
            plan["plan"][side] += delta
            for doc in adjusted.values():
                doc[part]["at_ns"] += delta
                doc["audit"][0 if delta > 0 else -1][endpoint] += delta
            self.assertEqual(
                prepare_linked(**args, **seal_coverage(plan, adjusted)), self.missing
            )
        broken = deepcopy(args)
        del broken["captures"]["core"]
        self.assertEqual(prepare_linked(**broken, **sealed), self.missing)
        observed = json.loads(args["capture_bytes"])
        observed["witnesses"]["engine"]["continuous"] = False
        raw = ids.wire(observed)
        broken = dict(args, capture_bytes=raw, capture_pin=ids.timeline.digest(raw))
        self.assertEqual(prepare_linked(**broken, **sealed), self.missing)

    def test_strict_qualification_preserves_pause_errors_and_missing_sources(self):
        args, manifest, docs, v1 = linked_window()
        trial = server.q.QualificationTests()
        trial.setUp()
        limits = replace(trial.limits, require_request_ids=True, max_p99_ratio=1.05)
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "server.json"

        def evaluate(payload):
            verdict = qualify_window(
                args["report"],
                trial.verified,
                limits=limits,
                worker_evidence=trial.samples,
                server_evidence=payload,
            )
            self.assertTrue(
                verdict["measurement_valid"]
                and verdict["drain_ok"]
                and verdict["proof_ok"]
            )
            return verdict

        for source, field in (
            (None, None),
            ("rank2", "cuda_oom"),
            ("gateway", "errors"),
            ("engine", "preemptions"),
        ):
            with self.subTest(source=source, field=field):
                records = deepcopy(docs)
                if source:
                    records[source]["closing"]["totals"][field] += 1
                    records[source]["audit"][1]["increments"][field] += 1
                fragment = prepare_linked(**args, **seal_coverage(manifest, records))
                self.assertEqual(fragment["status"], "coverage_only")
                # Only this test has independent synthetic V1 token events.
                doc = dict(v1, coverage=fragment["coverage"])
                result = evaluate(server.write_evidence(path, doc))
                self.assertEqual(
                    result["qualification_scope"], "verified_server_events"
                )
                self.assertTrue(result["sample_sufficient"])
                self.assertEqual(result["inference_slo_ok"], source is None)
                self.assertEqual(result["qualified"], source is None)
        del docs["rank3"]
        self.assertEqual(
            prepare_linked(**args, **seal_coverage(manifest, docs)), self.missing
        )
        missing = evaluate(None)
        self.assertEqual(missing["qualification_scope"], "server_evidence_missing")
        self.assertEqual(missing["controlled"]["server_itl_ms"]["n"], 0)
        self.assertFalse(missing["qualified"])
        del doc["coverage"]["rank3"]
        partial = evaluate(server.write_evidence(path, doc))
        self.assertEqual(partial["qualification_scope"], "server_evidence_invalid")
        self.assertFalse(partial["qualified"])


if __name__ == "__main__":
    if sys.argv[1:] in (["--example"], ["--matrix"]):
        print(
            json.dumps(
                sample() if sys.argv[1] == "--example" else run_matrix(),
                sort_keys=True,
                indent=2,
            )
        )
    else:
        unittest.main()
