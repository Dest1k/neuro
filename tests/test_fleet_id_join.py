"""Synthetic attempt metadata only. No prompts, live captures, clocks or sockets."""

import json
import sys
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fleet_id_join import collect_linked, join
from fleet_qualification import qualify_window

if __package__:
    from . import test_fleet_timebase as timeline
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_fleet_timebase as timeline


def check(ok, case):
    if not ok:
        raise AssertionError(case)


def wire(o):
    return json.dumps(
        o, ensure_ascii=True, separators=(",", ":"), sort_keys=True
    ).encode()


def encode(docs):
    return {k: wire(v) for k, v in docs.items()}


def seal(raw):
    return {k: sha256(v).hexdigest() for k, v in raw.items()}


SLOTS = ("0a", "1a", "2a", "3a", "3b", "4a", "5a", "6a", "6b", "7a")
ROLES = ("client", "gateway", "controller", "api", "core")


def fixture(
    run="sample-A", profile=None, branch=None, identical=False, *, request_ids=None
):
    plan = {"run": run, "sources": {r: run + "-" + r for r in ROLES}, "attempts": []}
    docs = {r: {"complete": True, "events": []} for r in ROLES}
    expected = []

    def emit(role, op, **fields):
        docs[role]["events"].append(
            dict(run=run, source_id=plan["sources"][role], op=op, **fields)
        )

    for i, slot in enumerate(SLOTS):

        def fake(label, slot=slot):
            return sha256(
                ("synthetic/" + run + "/" + label + "/" + slot).encode()
            ).hexdigest()[:32]

        rid = fake("client") if request_ids is None else request_ids[i]
        ctl = UUID(hex=fake("controller"), version=4).hex
        external = "chatcmpl-" + rid
        # Stand-in internals deliberately have no parseable relationship to client IDs.
        internal = external if identical else "opaque-" + fake("core")
        kind = profile or ("standard", "extended")[i % 2]
        route = branch or ("text", "image", "other")[i % 3]
        finish = ("length", "stop")[i % 2]
        client = i % 2
        attempt = {"request_id": rid, "profile": kind, "branch": route}
        plan["attempts"].append(attempt)
        expected.append({"request_id": rid, "control_id": ctl, "engine_id": internal})
        emit("client", "json_sse", request_id=rid, external_id=external, finish=finish)
        emit("gateway", "bound", **attempt, control_id=ctl)
        emit("gateway", "generation_sent", request_id=rid, control_id=ctl)
        emit("gateway", "closed", control_id=ctl, outcome="complete")
        emit("controller", "admitted", control_id=ctl)
        emit("api", "generate", request_id=rid, selected_id=rid, external_id=external)
        emit("api", "registered", external_id=external, engine_id=internal)
        emit(
            "core",
            "decoded_add",
            external_id=external,
            engine_id=internal,
            client_index=client,
        )
        emit(
            "core",
            "new_generation",
            engine_id=internal,
            client_index=client,
            abort_immediately=False,
            resumable=False,
        )
        emit("core", "terminal", engine_id=internal, client_index=client, finish=finish)
    return plan, docs, {"status": "identity_only", "run": run, "rows": expected}


def events(docs, op):
    return [e for d in docs.values() for e in d["events"] if e["op"] == op]


def shuffled(docs):
    for doc in docs.values():
        doc["events"].sort(key=lambda e: sha256(wire(e)).digest())
    return docs


def sample():
    plan, docs, expected = fixture()
    raw = encode(shuffled(docs))
    return {
        "synthetic": True,
        "plan": plan,
        "sources": docs,
        "pins": seal(raw),
        "expected": expected,
    }


def run_matrix():
    positives, negatives = [], []

    missing = {"status": "server_evidence_missing"}

    def test(name, data, valid=False, *, raw=None, pins=None):
        p, d, expected = data
        raw = encode(d) if raw is None else raw
        result = join(p, raw, seal(raw) if pins is None else pins)
        check(result == (expected if valid else missing), name)
        (positives if valid else negatives).append(name)

    for profile in ("standard", "extended"):
        for branch in ("text", "image", "other"):
            test(profile + "-" + branch, fixture(profile=profile, branch=branch), True)
    test("same-external-and-internal", fixture(identical=True), True)
    p, d, expected = fixture()
    for role in ("gateway", "api", "core"):
        d[role]["events"].reverse()
    test("reverse-including-both-pairs", (p, d, expected), True)
    test("independent-permutations", (p, shuffled(d), expected), True)
    # Both slots are outstanding together in each pair. The API client_index,
    # profile, route and reason are identical. Completion order is inverted.
    pair_plan, pair_docs, pair_expected = fixture(profile="standard", branch="text")
    for role, doc in pair_docs.items():
        by_op = list(dict.fromkeys(e["op"] for e in doc["events"]))
        sets = {op: events(pair_docs, op) for op in by_op}
        interleaved = []
        for group in ("0", "1", "2", "3", "4", "5", "6", "7"):
            indices = [i for i, s in enumerate(SLOTS) if s.startswith(group)]
            for op in by_op:
                order = (
                    indices[::-1]
                    if op in ("json_sse", "closed", "terminal")
                    else indices
                )
                for pos in order:
                    row = sets[op][pos]
                    if "client_index" in row:
                        row["client_index"] = 0
                    if "finish" in row:
                        row["finish"] = "length"
                    interleaved.append(row)
        doc["events"] = interleaved
    test(
        "interleaved-pairs-same-metadata-reverse-end",
        (pair_plan, pair_docs, pair_expected),
        True,
    )
    p["attempts"].reverse()
    expected["rows"].reverse()
    test("presentation-follows-plan", (p, d, expected), True)
    test("new-run-fresh-ids", fixture("sample-B"), True)
    x = sample()
    check(join(x["plan"], encode(x["sources"]), x["pins"]) == x["expected"], "example")

    for role in ROLES:
        p, d, y = fixture()
        del d[role]
        test("missing-source-" + role, (p, d, y))
        p, d, y = fixture()
        d[role]["complete"] = False
        test("loss-" + role, (p, d, y))
        p, d, y = fixture()
        d[role]["events"][0]["source_id"] = "another-" + role
        test("wrong-producer-" + role, (p, d, y))
        p, d, y = fixture()
        d[role]["events"][0]["run"] = "sample-B"
        test("foreign-run-same-identifiers-" + role, (p, d, y))
        p, d, y = fixture()
        d[role] = fixture("sample-B")[1][role]
        test("foreign-capture-" + role, (p, d, y))
        p, d, y = fixture()
        pins = seal(encode(d))
        pins[role] = "0" * 64
        test("wrong-pin-" + role, (p, d, y), pins=pins)

    # For every stage drop each position once. Then mask each loss by duplicating
    # a different observation of that same type, preserving exact row counts.
    for role, doc in fixture()[1].items():
        for i, row in enumerate(doc["events"]):
            label = row["op"] + "-" + str(i)
            p, d, y = fixture()
            del d[role]["events"][i]
            test("missing-" + label, (p, d, y))
            p, d, y = fixture()
            same = events(d, row["op"])
            d[role]["events"][i] = same[(same.index(row) + 1) % 10]
            test("substitution-" + label, (p, d, y))

    for name, op, key, value in (
        ("render-is-not-forward", "generation_sent", "op", "render_sent"),
        ("render-is-not-generate", "generate", "op", "render"),
        ("reserve-alone", "admitted", "op", "reserved"),
        ("header-alone", "json_sse", "op", "header"),
        ("no-explicit-json-id", "generate", "request_id", None),
        ("header-shadow", "generate", "selected_id", "a" * 32),
        ("terminal-abort", "terminal", "finish", "abort"),
        ("terminal-error", "terminal", "finish", "error"),
        ("disconnect", "closed", "outcome", "disconnect"),
        ("cancelled", "closed", "outcome", "cancelled"),
        ("release-alone", "closed", "outcome", "release"),
        ("fake-success", "closed", "outcome", True),
        ("wrong-profile", "bound", "profile", "standard"),
        ("wrong-branch", "bound", "branch", "image"),
        ("cleanup-only", "new_generation", "abort_immediately", True),
        ("input-update", "new_generation", "resumable", True),
        ("bad-flag", "new_generation", "resumable", 0),
        ("switched-client", "decoded_add", "client_index", 99),
        ("bad-client-index", "terminal", "client_index", True),
        ("mismatched-finish", "terminal", "finish", "length"),
        ("foreign-external", "registered", "external_id", "foreign"),
        ("different-core-id", "decoded_add", "engine_id", "different"),
        ("lookalike-suffix", "terminal", "engine_id", "opaque-guess-1234abcd"),
        ("wrong-echo", "json_sse", "external_id", "other"),
        ("unknown-field", "bound", "unexpected", "unused"),
    ):
        p, d, y = fixture()
        events(d, op)[3][key] = value
        test(name, (p, d, y))

    for op, key in (
        ("generation_sent", "control_id"),
        ("generate", "external_id"),
        ("registered", "engine_id"),
        ("decoded_add", "engine_id"),
    ):
        p, d, y = fixture()
        a, b = events(d, op)[7:9]
        a[key], b[key] = b[key], a[key]
        test("swap-slots-" + op, (p, d, y))
    for key, relations in (
        ("control_id", ("bound", "generation_sent")),
        ("external_id", ("generate", "json_sse")),
        ("engine_id", ("registered", "decoded_add")),
    ):
        p, d, y = fixture()
        for op in relations:
            table = events(d, op)
            table[9][key] = table[0][key]
        test("repeat-warmup-id-in-post-" + key, (p, d, y))
    p, d, y = fixture()
    for op in ("bound", "generation_sent", "admitted", "closed"):
        events(d, op)[0]["control_id"] = "f" * 32
    test("malformed-uuid4-throughout", (p, d, y))
    p, d, y = fixture()
    for op in ("bound", "generation_sent", "admitted", "closed"):
        events(d, op)[4]["control_id"] = events(d, op)[3]["control_id"]
    test("duplicate-controller-uuid-in-pair", (p, d, y))
    p, d, y = fixture()
    for op in ("registered", "decoded_add", "new_generation", "terminal"):
        events(d, op)[8]["engine_id"] = events(d, op)[7]["engine_id"]
    test("duplicate-internal-id-in-pair", (p, d, y))
    p, d, y = fixture()
    for op in ("terminal", "json_sse"):
        events(d, op)[8]["finish"] = "abort"
    test("consistent-abort", (p, d, y))
    p, d, y = fixture()
    d["core"]["events"].append(dict(events(d, "terminal")[3], finish="abort"))
    test("abort-plus-success", (p, d, y))
    p, d, y = fixture()
    d["api"]["events"].append(dict(events(d, "registered")[4], engine_id="second"))
    test("unplanned-child-or-retry", (p, d, y))
    p, d, y = fixture()
    for op in ("registered", "decoded_add", "new_generation"):
        events(d, op)[3]["engine_id"] = "replacement"
    test("retry-with-old-terminal-same-run", (p, d, y))
    p, d, y = fixture()
    for op in ("bound", "generation_sent", "admitted"):
        events(d, op)[3]["control_id"] = UUID(int=7, version=4).hex
    test("retry-with-old-close-same-run", (p, d, y))
    p, d, y = fixture("sample-B")
    old = fixture()[1]
    stale = dict(events(old, "terminal")[4], finish="abort")
    events(d, "terminal")[4].update(stale)
    test("retry-with-prior-run-cancellation", (p, d, y))
    p, d, y = fixture()
    p["attempts"][9] = p["attempts"][0]
    test("duplicate-plan", (p, d, y))
    p, d, y = fixture()
    p["attempts"].pop()
    test("no-post-check", (p, d, y))
    p, d, y = fixture()
    raw = encode(d)
    raw["core"] = b'{"complete":true,' + raw["core"][1:]
    test("duplicate-json-key", (p, d, y), raw=raw)
    p, d, y = fixture()
    raw = encode(d)
    pins = seal(raw)
    raw["gateway"] += b" "
    test("post-seal-change", (p, d, y), raw=raw, pins=pins)
    check(len(set(positives + negatives)) == len(positives) + len(negatives), "names")
    return {
        "synthetic": True,
        "plan_slots": SLOTS,
        "positive": positives,
        "negative": negatives,
        "totals": {
            "identity_only": len(positives),
            "server_evidence_missing": len(negatives),
        },
    }


def linked(index=6, slot=1):
    report, plan, capture = timeline.example(index, slot)
    identity, docs, expected = fixture(
        plan["group"]["run"], request_ids=plan["request_ids"]
    )
    for op in ("json_sse", "terminal"):
        for record in events(docs, op):
            record["finish"] = "length"
    selected = next(
        r for r in expected["rows"] if r["request_id"] == plan["stream"]["request_id"]
    )
    capture["proxy"].update(selected)
    capture["control"]["control_id"] = selected["control_id"]
    capture["engine"]["engine_id"] = selected["engine_id"]
    timeline.seal(report, plan, capture)
    return report, plan, capture, identity, shuffled(docs)


def evaluate(report, plan, capture, identity, docs):
    a, b = wire(plan), wire(capture)
    raw = encode(docs)
    return collect_linked(
        report,
        a,
        timeline.digest(a),
        b,
        timeline.digest(b),
        identity_plan=identity,
        captures=raw,
        pins=seal(raw),
    )


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.missing = {"status": "server_evidence_missing"}

    def test_source_matrix(self):
        self.assertEqual(
            run_matrix()["totals"],
            {"identity_only": 12, "server_evidence_missing": 275},
        )

    def test_agreeing_sources_can_cross_pair_slots(self):
        for start in (3, 7):
            with self.subTest(start=start):
                p, d, _ = fixture()
                for op in ("json_sse", "terminal"):
                    for record in events(d, op)[start : start + 2]:
                        record["finish"] = "length"
                for op in ("json_sse", "generate"):
                    a, b = events(d, op)[start : start + 2]
                    a["external_id"], b["external_id"] = (
                        b["external_id"],
                        a["external_id"],
                    )
                raw = encode(d)
                self.assertEqual(join(p, raw, seal(raw)), self.missing)

    def test_foreign_external_id_everywhere(self):
        p, d, _ = fixture()
        for op in ("json_sse", "generate", "registered", "decoded_add"):
            events(d, op)[0]["external_id"] = "chatcmpl-" + "f" * 32
        raw = encode(d)
        self.assertEqual(join(p, raw, seal(raw)), self.missing)

    def test_all_controlled_slots_unchanged(self):
        for index, slot in ((4, 0), (5, 0), (6, 0), (6, 1)):
            with self.subTest(index=index, slot=slot):
                args = linked(index, slot)
                before = wire(args)
                result = evaluate(*args)
                self.assertEqual(result["status"], "comparable")
                self.assertEqual(result, timeline.evaluate(*args[:3]))
                self.assertEqual(before, wire(args))

    def test_independently_resealed_wrong_projection(self):
        # TIMEBASE1 on its own sees consistent records in all four cases.
        for change in ("engine", "control", "run", "other_pair"):
            with self.subTest(change=change):
                report, plan, capture, identity, docs = linked()
                if change == "engine":
                    capture["proxy"]["engine_id"] = capture["engine"]["engine_id"] = (
                        "other-engine"
                    )
                elif change == "control":
                    capture["proxy"]["control_id"] = capture["control"][
                        "control_id"
                    ] = UUID(int=42, version=4).hex
                elif change == "run":
                    plan["group"]["run"] = "foreign"
                else:
                    identity["attempts"][3:5] = identity["attempts"][3:5][::-1]
                timeline.seal(report, plan, capture)
                self.assertEqual(
                    timeline.evaluate(report, plan, capture)["status"], "comparable"
                )
                with patch("fleet_timebase.collect") as timing:
                    self.assertEqual(
                        evaluate(report, plan, capture, identity, docs), self.missing
                    )
                    timing.assert_not_called()

    def test_client_window_binding(self):
        for change in (
            "header",
            "mixed",
            "warmup",
            "post",
            "digest",
            "unfinished",
            "missing",
            "plan",
            "slots",
            "wrong_slot",
            "wrong_group",
        ):
            with self.subTest(change=change):
                report, plan, capture, identity, docs = linked()
                calls = report["calls"]
                if change == "header":
                    for call in calls:
                        for member in call["batch"]:
                            member["request_id_mode"] = "header"
                elif change == "mixed":
                    calls[7]["batch"][0]["request_id_mode"] = "header"
                elif change in ("warmup", "post"):
                    calls[0 if change == "warmup" else 7]["batch"][0][
                        "finish_reason"
                    ] = "stop"
                elif change == "digest":
                    capture["calls_sha256"] = "0" * 64
                elif change == "unfinished":
                    report["finished"] = False
                elif change == "missing":
                    del capture["engine"]["engine_id"]
                elif change == "plan":
                    plan["request_ids"][0] = "e" * 32
                elif change == "wrong_slot":
                    plan["stream"]["slot"] = 0
                elif change == "wrong_group":
                    plan["group"]["request_ids"].reverse()
                else:
                    calls[3]["batch"].reverse()
                if change != "digest":
                    timeline.seal(report, plan, capture)
                with patch("fleet_timebase.collect") as timing:
                    self.assertEqual(
                        evaluate(report, plan, capture, identity, docs), self.missing
                    )
                    timing.assert_not_called()

    def test_clock_failure_survives_matching_ids(self):
        report, plan, capture, identity, docs = linked()
        capture["witnesses"]["engine"]["continuous"] = False
        self.assertEqual(
            evaluate(report, plan, capture, identity, docs), {"status": "incomparable"}
        )

    def test_no_server_qualification_by_identity(self):
        args = linked()
        self.assertEqual(evaluate(*args)["status"], "comparable")
        trial = timeline.fixtures.q.QualificationTests()
        trial.setUp()
        result = qualify_window(
            args[0],
            trial.verified,
            limits=replace(trial.limits, require_request_ids=True),
            worker_evidence=trial.samples,
        )
        self.assertFalse(result["qualified"])
        self.assertEqual(result["qualification_scope"], "server_evidence_missing")
        self.assertEqual(result["controlled"]["server_itl_ms"]["n"], 0)


if __name__ == "__main__":
    if sys.argv[1:] in (["--example"], ["--matrix"]):
        print(
            json.dumps(
                sample() if sys.argv[1] == "--example" else run_matrix(),
                indent=2,
                sort_keys=True,
            )
        )
    else:
        unittest.main()
