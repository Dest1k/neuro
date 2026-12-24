# SPDX-License-Identifier: MIT
"""Read-only archive checks for SITE116 and issued SCALE26 B operations."""
import json
import os
import re
import stat
from hashlib import sha256
from pathlib import Path


def need(ok):
    if not ok:
        raise ValueError("unverified archive evidence")


def read(path):
    before = path.lstat()
    need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and path.resolve(strict=True) == path)
    data = path.read_bytes()
    after = path.lstat()
    need(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns
         and before.st_size == len(data) == after.st_size)
    return data


def digest(data):
    return sha256(data).hexdigest()


def wire(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def site116_ok(other, j, ledger):
    """Check this historical cleanup under the caller's lock. Never authorizes a run."""
    try:
        other, j, ledger = map(Path, (other, j, ledger))
        need(j.is_absolute() and j.resolve(strict=True) == j)
        need(other == j / "live19/scale26/b24" and ledger == j.parent / "ledger.jsonl")
        root = other.parent
        source = read(root / "site116/before-issue.json")
        need(digest(source) == "f490c2add074d5d18271eb25c5f51942a2c562f86514dab2c9be613e9bc930b9")
        report = json.loads(source)

        # Pin the complete local tree, including the failed second part and witness
        # sources outside the 15 report pins. Hash sorted SHA256SUMS-format lines.
        files = {}
        for folder in ("b24", "b24/placement", "b24/release", "site116/partial"):
            path = root / folder
            need(path.resolve(strict=True) == path)
            for name in os.listdir(path):
                rel = folder + "/" + name
                if rel not in ("b24/placement", "b24/release"):
                    files[rel] = read(path / name)
        manifest = "".join(f"{digest(files[k])}  {k}\n" for k in sorted(files))
        need(digest(manifest.encode()) == "c5e4006da1098f0da721cf779e32833234512f816ca2855504c76c9fbf1ac730")
        for key, pin in report["pins"].items():
            need(digest(files[key] if key in files else read(root / key)) == pin)

        binding = json.loads(files["b24/binding.json"])
        op, generation = binding["operation"], binding["generation"]
        identity = digest(files["b24/binding.json"])
        need(op == report["local_candidate"] and json.loads(files["b24/prepared.json"])["binding"] == identity)
        need(report["issued"] is report["spent"] is report["window_started"] is False)
        need(report["partial_removed"] is True and report["remaining"] == 0)
        need("spent-" + op + ".json" not in os.listdir(j))

        # Later operations append to the ledger. Only the original prefix is pinned.
        log = read(ledger)
        rows = log.splitlines(keepends=True)
        need(log.endswith(b"\n") and len(rows) >= 220 and rows[219] == read(root / "b22/worker-closed.json"))
        need(digest(b"".join(rows[:220])) == binding["prior_ledger"] == report["ledger"])
        tokens = (op, generation, identity)
        need(all(token.encode() not in log for token in tokens))
        for raw in rows[220:]:
            record = json.loads(raw)
            need(type(record) is dict and all(t not in str(record) for t in tokens))

        part = json.loads(files["b24/placement/part0.json"])["data"]
        partial = "site116/partial/"
        prefix = files[partial + "prefix.xz.part"]
        need(part["generation"] == generation and part["index"] == part["offset"] == 0)
        need(part["end"] == len(prefix) == report["partial_bytes"])
        need(part["chunk"] == part["prefix"] == digest(prefix) == report["partial_sha256"])
        survey, dispose, verify = (json.loads(files[partial + n + ".json"])["data"]
                                   for n in ("survey", "dispose", "verify"))
        need(all(r["operation"] == op and r["binding"] == identity for r in (part, survey, dispose, verify)))
        need(all(r["independent"] is True and r["before"]["at"] < r["after"]["at"]
                 and r["before"]["gate"]["open"] is r["after"]["gate"]["open"] is True
                 for r in (survey, dispose, verify)))
        need(survey["after"]["at"] < dispose["before"]["at"] and dispose["after"]["at"] < verify["before"]["at"])
        need(survey["exact"] is True and survey["size"] == dispose["size"] == len(prefix))
        need(survey["prefix"] == dispose["prefix"] == part["prefix"])
        need(dispose["survey"] == digest(files[partial + "survey.json"]))
        need(dispose["removed"] == 1 and dispose["directory_removed"] is dispose["missing"] is True)
        need(verify["dispose"] == digest(files[partial + "dispose.json"]))
        need(verify["absent"] is verify["protection"]["safe"] is True and verify["after"] == report["postcheck"])
        return True
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return False


def issued_ok(other, j, ledger):
    """Read an issued B archive under the caller's lock, without any live effect."""
    def yes(data, fields):
        need(all(data[k] is True for k in fields.split()))

    def same(a, b, fields):
        need(all(wire(a[k]) == wire(b[k]) for k in fields.split()))

    def get(name):
        return json.loads(read(f / (name + ".json")))

    def pin(name):
        return digest(read(f / name))

    def reply(name):
        need(get(name + ".intent")["sha256"] == pin(name + ".inc"))
        return get(name)["data"]

    try:
        f, j, ledger = map(Path, (other, j, ledger))
        need(j.is_absolute() and j.resolve(strict=True) == j and ledger == j.parent / "ledger.jsonl")
        need(f.parent == j / "live19/scale26" and re.fullmatch("b[0-9]+", f.name))
        need(f.resolve(strict=True) == f)
        # Only the pre-354 format is covered by this archival check.
        # A newer placement requires replaying its own full decision chain.
        need("placement354" not in os.listdir(f))

        b, identity = get("binding"), pin("binding.json")
        op, generation = b["operation"], b["generation"]
        need(re.fullmatch("[0-9a-f]{32}", generation) and op == "S26-" + f.name.upper() + "-" + generation[:12])
        need(b["leg"] == "B" and get("prepared")["binding"] == identity)
        need(b["stage"] == pin("stage.inc") and b["version"] == pin("release.sha256"))

        lines = read(ledger).splitlines(keepends=True)
        records = [read(f / name) for name in ("issued.json", "closed.json", "worker-closed.json")]
        pos = lines.index(records[0])
        need(pos > 0 and lines[-1].endswith(b"\n") and lines[pos:pos+3] == records)
        need(sum(op.encode() in line for line in lines) == 3)
        prior = b"".join(lines[:pos])
        issued, closed, worker = map(json.loads, records)
        need(b["prior_ledger"] == digest(prior) and issued["previous"] == digest(lines[pos-1]))
        need(closed["previous"] == digest(records[0]) and worker["previous"] == digest(records[1]))
        for row in (issued, closed, worker):
            same(row, b, "operation authority event")
        same(issued, b, "generation leg version stage")
        need(issued["binding"] == identity and issued["issued"] is True)
        need(closed["grant"] is worker["grant"] is False)
        yes(closed, "spent slot_released service_verified")
        yes(worker, "worker_restored service_verified")
        proofs = set(os.listdir(f)) & {"success-evidence.json", "prelaunch-evidence.json",
                                        "no-window.json", "return-failure.json"}
        need(closed["proof"] in {pin(proof) for proof in proofs})

        intent = get("intent")
        spent = read(j / ("spent-" + op + ".json"))
        need(wire(intent) == wire({k: issued[k] for k in intent}))
        need(wire(json.loads(spent)) == wire(dict(intent, authority=b["authority"], ledger=digest(prior + records[0]))))
        delivery, sealed = get("delivery"), get("worker-retire/sealed")
        same(delivery, b, "generation version")
        sent = delivery["receipt"]
        need(delivery["ok"] is True and sent["binding"] == identity and sent["prefix"] == sent["xz"])
        count = sent["parts"]
        path = f / "placement"
        need(path.resolve(strict=True) == path and len(os.listdir(path)) == 3 * count and count > 0)
        prev, offset = None, 0
        for n in range(count):
            part = reply(f"placement/part{n}")
            same(part, b, "generation operation")
            same(part, sent, "binding parts total plan site pin xz raw spec_sha256")
            need(part["index"] == n and part["previous"] == prev and part["offset"] == offset < part["end"])
            prev, offset = digest(wire(part)), part["end"]
        need(offset == sent["total"] and wire(part) == wire(sent) == wire(sealed["seal"]["sent"]))

        slot, claim = get("retire/slot.closed"), get("retire/slot.intent")
        need(closed["retirement"] == pin("retire/slot.closed.json") and slot["intent"] == pin("retire/slot.intent.json"))
        same(claim, b, "operation authority event")
        need(slot["spent_preserved"] == claim["digest"] == digest(spent) and claim["links"] == 2)
        need(slot["copies"] == claim["preserved"] == pin("preserved.sha256"))
        need(slot["remaining"] == worker["remaining"] == 0)
        yes(slot, "slot_released service_available")
        removal = "retire/dispose"
        if f.name == "b06":
            # The first disposal failed before removal. The slot binds a distinct response.
            saved = get("retire/handoff-state")
            first = reply(removal)
            yes(saved, "aborted_before_remove unchanged")
            need(saved["no_effect"] == pin("retire/dispose.json") and saved["survey"] == pin("retire/survey2.json"))
            need(first["ok"] is first["disposed"] is False and first["removed"] == saved["removed"] == 0)
            removal = "retire/dispose2"
        need(claim["removal"] == pin(removal + ".json") and claim["return_check"] == pin("retire/verify.json"))
        removed, verified = reply(removal), reply("retire/verify")
        yes(removed, "ok locked independent released disposed verified_all absent_after protections")
        yes(verified, "ok locked independent released missing protections no_pending_action")
        need(removed["removed"] == slot["removed"] == closed["removed"])
        need(verified["final"]["open"] is True and verified["final"] == closed["final_gateway"])

        result, archive = get("worker-retire/returned"), get("worker-retire/archive")
        need(worker["proof"] == pin("worker-retire/returned.json") and result["ok"] is True)
        need(result["receipt"] == pin("worker-retire/dispose.json"))
        done = reply("worker-retire/dispose")
        need(wire(done) == wire(result["verified"]) and result["origin"] == archive["origin"] == sealed["origin"])
        yes(done, "independent locked missing released")
        info = sealed["seal"]["proof"]
        same(info, sent, "operation generation binding")
        yes(info, "clear gone restored group_empty")
        items = reply("worker-retire/read0")["items"]
        kept = {key: value[9] for key, value in items.items() if value[9] is not None}
        need(digest(wire(items)) == done["inventory"] and digest(wire(kept)) == done["archived"])
        need(done["archived"] == result["archive"] == archive["archive"])
        return done["removed"] == len(kept) and done["directories"] + len(kept) == len(items)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError):
        return False
