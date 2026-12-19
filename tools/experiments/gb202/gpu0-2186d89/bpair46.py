"""Bindings for the compact width comparison. No runner or authorization."""

import hashlib
import json
import re
from pathlib import Path

MANIFEST = "c4cc9ab2c47e0eb492beec4190b451058b8b390f59cf69ea06b0ffccab49443f"
HARNESS = "e7f026ee9767e4d19cdf4b79bf3a3a02ee9f04c09325ea54787ff3dec792f55f"
MIRROR = "0bcaa752eae5c011088b3fba0a8076b626ce903f1801bd4e6f81ca73439fd69c"

# Shared by the two independent report readers.
WORKERS = {
    "stock": "363fac26df79857ceb7e5984f57dd8d74ddb76463d362451a10522d799dd03d4",
    "b1": "fb58d8e2b35d5dd9020b7eeec1f6fb5629eccb327d9b26150f42b37e1eba57ee",
}
JOB_HASH = "25a6069fa3558773825a4e41748b057ce448dcba1ae7247b24caa20a7683bfec"


def slot(issue, order, variant):
    if order not in (("stock", "b1"), ("b1", "stock")):
        raise ValueError("width order")
    if not re.fullmatch("bc55-[a-f0-9]{24}", issue):
        raise ValueError("issue")
    return {
        "issue": issue,
        "variant": variant,
        "order": list(order),
        "ordinal": str(order.index(variant) + 1),
        "mode": "B",
        "sha256": WORKERS[variant],
        "workspace": issue + "-" + variant,
    }


def check_sample(binding, report):
    (sample,) = report["samples"]
    if (
        report["executable_sha256"] != binding["sha256"]
        or sample["job_sha256"] != JOB_HASH
    ):
        raise ValueError("worker or job")
    for item in (report, sample):
        if (
            item["batch"] is not True
            or item["controlled"] is not False
            or item["pipe"] is not False
        ):
            raise ValueError("not B")
        if {"timing", "pipe_sequence", "pipe_closed_at_exit"} & item.keys():
            raise ValueError("unexpected control data")
    return check_ledger(binding, sample["ledger"])


def check_ledger(binding, ledger):
    if (
        set(ledger) != {"path", "sha256", "bytes"}
        or type(ledger["bytes"]) is not int
        or ledger["bytes"] <= 0
    ):
        raise ValueError("ledger")
    name = (
        re.escape(binding["workspace"])
        + r"/neuro-rate-[a-z0-9_]{8}/job\.ledger\.compact1536"
    )
    if not re.fullmatch(name, ledger["path"]) or not re.fullmatch(
        "[a-f0-9]{64}", ledger["sha256"]
    ):
        raise ValueError("ledger identity")
    return ledger


def read_stage(binding, raw, receipt, rates):
    """Apply the BCEXIT7 reader to this slot only. The caller supplies a fresh module."""
    if binding != slot(binding["issue"], tuple(binding["order"]), binding["variant"]):
        raise ValueError("unexpected slot")
    if rates.KIT != MIRROR:
        raise ValueError("stale reader")
    row = json.loads(raw, object_pairs_hook=rates.unique_keys)
    ledger = check_sample(binding, row)
    if ledger != receipt or not 5.7 <= row["samples"][0]["job_seconds"] < 12:
        raise ValueError("ledger or duration")
    rates.KIT = binding["sha256"]
    return dict(rates.sample(row, "B"), binding=binding, ledger=ledger)


def verify_upload(root):
    root = Path(root)
    manifest = (root / "SHA256SUMS").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("upload manifest")
    for variant, expected in WORKERS.items():
        relative = variant + "/neuro_miner"
        path = root / relative
        if (
            f"{expected}  {relative}" not in manifest.decode().splitlines()
            or path.resolve(strict=True) != root.resolve() / relative
            or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            raise ValueError("worker bytes")


def driver(data):
    """Adapt only the pinned D/E bench. Imports still come from the verified tools cwd."""
    if hashlib.sha256(data).hexdigest() != HARNESS:
        raise ValueError("bench hash")
    text = data.decode()
    for before, after in (
        ("str(Path(__file__).resolve().parent)", "str(Path.cwd())"),
        (
            'tempfile.TemporaryDirectory(prefix="neuro-rate-")',
            'tempfile.TemporaryDirectory(prefix="neuro-rate-", dir=os.environ["TMPDIR"])',
        ),
        (
            "        return sample\n",
            """        from bench_inference import JOB
        if journal.is_symlink() or journal.stat().st_nlink != 1:
            raise ValueError("unexpected ledger")
        sample["ledger"] = dict(path=str(journal.relative_to(root.parent.parent)),
                                sha256=hashlib.sha256(journal.read_bytes()).hexdigest(),
                                bytes=journal.stat().st_size)
        sample["job_sha256"] = hashlib.sha256(json.dumps(JOB, sort_keys=True).encode()).hexdigest()
        return sample
""",
        ),
    ):
        if text.count(before) != 1:
            raise ValueError("bench layout")
        text = text.replace(before, after)
    compile(text, "bench_panel_rate.py", "exec")
    return text.encode()


def compare(forward, reverse):
    """Consume only two results already checked by the guarded operator."""
    issues = set()
    ledgers = set()
    result = []
    for record, order in zip(
        (forward, reverse), (("stock", "b1"), ("b1", "stock")), strict=True
    ):
        issue = record["issue"]
        if issue in issues or record["order"] != list(order):
            raise ValueError("repeated issue or wrong order")
        issues.add(issue)
        for variant in order:
            sample = record[variant]
            expected = slot(issue, order, variant)
            if sample["binding"] != expected or sample["mode"] != "B":
                raise ValueError("unbound stage")
            ledger = check_ledger(expected, sample["ledger"])
            if ledger["path"] in ledgers:
                raise ValueError("ledger reuse")
            ledgers.add(ledger["path"])
        result.append(
            {
                k: record["b1"][k]["th_s"] / record["stock"][k]["th_s"]
                for k in ("wall", "steady")
            }
        )
    return result
