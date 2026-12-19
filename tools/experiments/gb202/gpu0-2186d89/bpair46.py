"""Fixed compact B comparisons. No runner or authorization."""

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


# Control, experiment, verified upload. Do not infer the roles from launch order.
PAIRS = {
    "width": ("stock", "b1", MANIFEST),
    "reserve": ("b1", "b1-one", MANIFEST),
    "reset": (
        "early",
        "late",
        "9086f7dfcc82d9d00d505980b43c1e457fc4543678f674c7bb969a0cfbdc34ff",
    ),
    "panel": (
        "batch",
        "direct",
        "5d041720f06f3b2bd727df013ea40e460bb753cd8dfc91e83ccc75ae17961bd3",
    ),
}
DIGESTS = {
    **WORKERS,
    "b1-one": "c24d8e97f835c34966e85f34d6fc2e7e8d69ac7adbfc5828886e8f6487c30bff",
    "early": "558ad12755d83277a86fbfdfeb6aa3ed41fa8c50912ca229fb52868d0f79b318",
    "late": "d2d209928a9a561a77ebf94433e053bbcb33a718e6fbaeee77ed14673805f4f9",
    "batch": "9181b0415934d4428b053c6ce660aa213be6515aa72b534e891e0f1e83e78a92",
    "direct": "ce13a6535f871557d9750d047d84a05d5b07145944b3d1a31fc9f2bf8ae75596",
}


def plan(pair, *, reverse=False):
    """Select the comparison before reading any report or constructing a command."""
    if pair not in PAIRS or type(reverse) is not bool:
        raise ValueError("unapproved comparison")
    control, experiment, manifest = PAIRS[pair]
    order = [control, experiment]
    return {
        "pair": pair,
        "manifest": manifest,
        "order": order[::-1] if reverse else order,
        "workers": {k: DIGESTS[k] for k in order},
    }


def slot(issue, order, variant, *, pair="width"):
    selected = plan(pair)
    forward = tuple(selected["order"])
    if isinstance(order, list):
        order = tuple(order)
    if order not in (forward, forward[::-1]) or variant not in order:
        raise ValueError("pair order")
    if not re.fullmatch("bc55-[a-f0-9]{24}", issue):
        raise ValueError("issue")
    # Keep existing width receipts readable. b1 also occurs in the reserve pair.
    prefix = issue if pair == "width" else issue + "-" + pair
    return {
        "issue": issue,
        "variant": variant,
        "order": list(order),
        "ordinal": str(order.index(variant) + 1),
        "mode": "B",
        "sha256": selected["workers"][variant],
        "workspace": prefix + "-" + variant,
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


def read_stage(binding, raw, receipt, rates, *, pair="width"):
    """Apply the BCEXIT7 reader to this slot only. The caller supplies a fresh module."""
    if binding != slot(
        binding["issue"], tuple(binding["order"]), binding["variant"], pair=pair
    ):
        raise ValueError("unexpected slot")
    if rates.KIT != MIRROR:
        raise ValueError("stale reader")
    row = json.loads(raw, object_pairs_hook=rates.unique_keys)
    ledger = check_sample(binding, row)
    if ledger != receipt or not 5.7 <= row["samples"][0]["job_seconds"] < 12:
        raise ValueError("ledger or duration")
    rates.KIT = binding["sha256"]
    return dict(rates.sample(row, "B"), binding=binding, ledger=ledger)


def verify_upload(root, *, pair="width"):
    selected = plan(pair)
    root = Path(root)
    manifest = (root / "SHA256SUMS").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != selected["manifest"]:
        raise ValueError("upload manifest")
    for variant, expected in selected["workers"].items():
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


def ratio(record, *, pair="width"):
    """Read one operator-validated pass. Report experiment / control in either order."""
    control, experiment = plan(pair)["order"]
    order = tuple(record["order"])
    if order not in ((control, experiment), (experiment, control)):
        raise ValueError("wrong pair")
    if (pair != "width" or "comparison" in record) and record.get("comparison") != plan(
        pair, reverse=order[0] == experiment
    ):
        raise ValueError("plan mismatch")
    for variant in (control, experiment):
        sample = record[variant]
        expected = slot(record["issue"], order, variant, pair=pair)
        if sample["binding"] != expected or sample["mode"] != "B":
            raise ValueError("unbound stage")
        check_ledger(expected, sample["ledger"])
    return {
        k: record[experiment][k]["th_s"] / record[control][k]["th_s"]
        for k in ("wall", "steady")
    }


def compare(forward, reverse, *, pair="width"):
    """Consume only two results already checked by the guarded operator."""
    order = plan(pair)["order"]
    if (
        forward["issue"] == reverse["issue"]
        or forward["order"] != order
        or reverse["order"] != order[::-1]
    ):
        raise ValueError("repeated issue or wrong order")
    result = [ratio(record, pair=pair) for record in (forward, reverse)]
    ledgers = {
        record[k]["ledger"]["path"] for record in (forward, reverse) for k in order
    }
    if len(ledgers) != 4:
        raise ValueError("ledger reuse")
    return result
