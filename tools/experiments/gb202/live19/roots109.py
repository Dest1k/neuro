"""Validate distinct locally verified work across two or four physical GPUs.

Inputs come from the existing proof decoder and independent verifier. This
function neither verifies cryptography nor grants pool credit or GPU access.
"""

import re


def audit_work(workers):
    if type(workers) not in (list, tuple) or len(workers) not in (2, 4):
        raise ValueError("expected two or four workers")
    physical = set()
    roots = set()
    hashes = set()
    common = None
    total = 0
    for worker in workers:
        if type(worker) is not dict:
            raise ValueError("invalid worker")
        uuid = worker.get("gpu_uuid")
        if (type(uuid) is not str or re.fullmatch(
                r"GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
                uuid, flags=re.IGNORECASE) is None):
            raise ValueError("invalid physical GPU")
        uuid = uuid.lower()
        if uuid in physical:
            raise ValueError("duplicate physical GPU")
        physical.add(uuid)
        if type(worker.get("visible_device")) is not int or worker["visible_device"] != 0:
            raise ValueError("visible device must be zero")
        identity = tuple(worker.get(key) for key in
                         ("panel_mode", "stock_difficulty", "job_id", "target"))
        if (identity[0] != "compact" or identity[1] is not True
                or type(identity[2]) is not str or not identity[2]
                or type(identity[3]) is not str
                or re.fullmatch("[0-9a-f]{64}", identity[3]) is None
                or int(identity[3], 16) <= 0):
            raise ValueError("expected compact stock job")
        if common is None:
            common = identity
        elif identity != common:
            raise ValueError("workers have different jobs")
        proofs = worker.get("proofs")
        if type(proofs) not in (list, tuple) or not proofs:
            raise ValueError("empty worker proof set")
        for proof in proofs:
            if (type(proof) is not dict or proof.get("verified") is not True
                    or type(proof.get("root_a")) is not str
                    or re.fullmatch("[0-9a-f]{64}", proof["root_a"]) is None
                    or type(proof.get("proof_sha256")) is not str
                    or re.fullmatch("[0-9a-f]{64}", proof["proof_sha256"]) is None):
                raise ValueError("unverified or malformed proof")
            if proof["root_a"] in roots:
                raise ValueError("duplicate root")
            if proof["proof_sha256"] in hashes:
                raise ValueError("duplicate proof")
            roots.add(proof["root_a"])
            hashes.add(proof["proof_sha256"])
            total += 1
    return dict(local_work_distinct=True, workers=len(workers),
                physical_gpus=len(physical), proofs=total,
                unique_roots=len(roots), unique_proofs=len(hashes),
                pool_acceptance_checked=False)
