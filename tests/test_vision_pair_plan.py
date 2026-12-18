"""Check the offline selection and exact request identities, without a model."""
import base64
from collections import Counter
import hashlib
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import vision_pair_plan as plan


class PairPlan(unittest.TestCase):
    def test_isolated_export(self):
        output = subprocess.check_output([sys.executable, "-IB", plan.__file__, "edges"])
        self.assertEqual([json.loads(line) for line in output.splitlines()],
                         list(plan.records("edges")))

    def test_positions_partition_and_phase_order(self):
        seen = set()
        for part, count in (("edges", 52), ("questions", 68)):
            rows = list(plan.records(part))
            self.assertEqual(len(rows), count)
            for i in range(0, count, 2):
                a, b = rows[i:i + 2]
                self.assertEqual((a["order"], a["phase"]), (i + 1, "first"))
                self.assertEqual(b, dict(a, phase="repeat", order=i + 2))
                self.assertNotIn(a["trial"], seen)
                seen.add(a["trial"])
                self.assertEqual(a["trial"].endswith("-edges-64-none"), part == "edges")
        self.assertEqual(seen, {t.key for t in plan.vision.local() if t.border == "none"})
        with self.assertRaises(ValueError):
            list(plan.trials("unplanned"))

    @unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "scenes require Pillow and NumPy")
    def test_complete_screen_triplets(self):
        rows = list(plan.trials("screens"))
        self.assertEqual(len(rows), 36)
        self.assertTrue(all(phase == "first" for phase, _ in rows))
        self.assertEqual(len({t.key for _, t in rows}), 36)
        families = ("top1", "sequence", "scan", "board", "document", "photo")
        self.assertEqual([(t.size, t.family) for _, t in rows[::3]],
                         [(size, f) for size in (576, 64) for f in families])
        for i in range(0, len(rows), 3):
            triple = [t for _, t in rows[i:i + 3]]
            self.assertEqual([t.border for t in triple], ["none", "white", "black"])
            self.assertEqual(len({(t.originals, t.question, t.expected) for t in triple}), 1)
            self.assertEqual(len(triple[0].originals), 2)

    def test_input_hash_excludes_only_model(self):
        counts = Counter()
        for row in plan.records("edges"):
            payload = row["request"].copy()
            self.assertEqual(payload.pop("model"), "fixture")
            body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual(hashlib.sha256(body).hexdigest(), row["input_sha256"])
            imgs = payload["messages"][0]["content"][:-1]
            digests = [hashlib.sha256(base64.b64decode(image["image_url"]["url"].split(",")[1],
                                                       validate=True)).hexdigest() for image in imgs]
            self.assertEqual(digests, row["png_sha256"])
            counts[len(imgs)] += 1
        self.assertEqual(counts, {4: 10, 8: 14, 16: 14, 100: 14})


if __name__ == "__main__":
    unittest.main()
