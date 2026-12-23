"""Synthetic identity and double-accounting checks for two or four Peer workers."""

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from roots109 import audit_work

UUIDS = [f"GPU-00000000-0000-0000-0000-{i:012d}" for i in range(8)]
TARGET = f"{1 << 203:064x}"


def worker(index, proofs):
    return dict(gpu_uuid=UUIDS[index], visible_device=0, panel_mode="compact",
                stock_difficulty=True, job_id="bench-203", target=TARGET,
                pid=1000 + index, work=f"synthetic-{index}",
                wallet="fixture", generation=1, proofs=proofs)


def proof(index, *, root=None, digest=None, verified=True):
    return dict(root_a=f"{index + 1:064x}" if root is None else root,
                proof_sha256=f"{index + 101:064x}" if digest is None else digest,
                verified=verified)


class Roots109Tests(unittest.TestCase):
    def test_two_workers_have_distinct_verified_local_work(self):
        workers = [worker(0, [proof(0), proof(1)]), worker(1, [proof(2)])]
        self.assertEqual(audit_work(workers), dict(
            local_work_distinct=True, workers=2, physical_gpus=2,
            proofs=3, unique_roots=3, unique_proofs=3,
            pool_acceptance_checked=False))

    def test_four_workers_have_distinct_verified_local_work(self):
        workers = [worker(i, [proof(i)]) for i in range(4)]
        result = audit_work(workers)
        self.assertEqual((result["workers"], result["physical_gpus"]), (4, 4))
        self.assertEqual(result["proofs"], 4)

    def test_process_path_wallet_and_generation_do_not_hide_duplicate_root(self):
        workers = [worker(0, [proof(0)]), worker(1, [proof(1, root=proof(0)["root_a"])])]
        workers[1].update(pid=9999, work="other", wallet="other", generation=99)
        with self.assertRaisesRegex(ValueError, "duplicate root"):
            audit_work(workers)

    def test_duplicate_proof_hash_and_within_worker_root_are_rejected(self):
        cases = (
            [worker(0, [proof(0)]), worker(1, [proof(1, digest=proof(0)["proof_sha256"])])],
            [worker(0, [proof(0), proof(1, root=proof(0)["root_a"])]), worker(1, [proof(2)])],
        )
        for workers in cases:
            with self.subTest(workers=workers), self.assertRaises(ValueError):
                audit_work(workers)

    def test_same_physical_uuid_is_not_two_gpus(self):
        workers = [worker(0, [proof(0)]), worker(1, [proof(1)])]
        workers[1]["gpu_uuid"] = workers[0]["gpu_uuid"].lower()
        with self.assertRaisesRegex(ValueError, "physical GPU"):
            audit_work(workers)

    def test_every_worker_needs_nonempty_verified_proofs(self):
        cases = []
        empty = [worker(0, [proof(0)]), worker(1, [proof(1)])]
        empty[1]["proofs"] = []
        cases.append(empty)
        unverified = [worker(0, [proof(0)]), worker(1, [proof(1, verified=False)])]
        cases.append(unverified)
        malformed = [worker(0, [proof(0)]), worker(1, [dict(proof(1), root_a="bad")])]
        cases.append(malformed)
        for workers in cases:
            with self.subTest(workers=workers), self.assertRaises(ValueError):
                audit_work(workers)

    def test_visible_zero_and_same_compact_stock_job_are_required(self):
        changes = ("visible_device", "panel_mode", "stock_difficulty", "job_id", "target")
        for field in changes:
            with self.subTest(field=field):
                workers = [worker(0, [proof(0)]), worker(1, [proof(1)])]
                workers[1][field] = {
                    "visible_device": 1, "panel_mode": "square",
                    "stock_difficulty": False, "job_id": "other", "target": "0" * 64,
                }[field]
                with self.assertRaises(ValueError):
                    audit_work(workers)

    def test_one_worker_and_excess_workers_are_out_of_scope(self):
        for count in (0, 1, 3, 5):
            with self.subTest(count=count), self.assertRaises(ValueError):
                audit_work([worker(i, [proof(i)]) for i in range(count)])


if __name__ == "__main__":
    unittest.main()
