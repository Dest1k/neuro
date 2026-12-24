# SPDX-License-Identifier: MIT
"""Synthetic, sealed two-window evidence. Never write into a real archive."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint_pair import compare, paired_reports
from silence import extract


def _encoded(obj):
    return json.dumps(obj, sort_keys=True).encode()


def _window(files, name, start, hits, *, ref=None, swap=False, usage=None):
    root = Path(name)
    leg = name[0].upper()
    blobs = {"client.py": (b"def _boot_ns(): return time.clock_gettime_ns(time.CLOCK_BOOTTIME)\n"
                           b"def exchange(*, clock=_boot_ns): pass\n"),
             "one.py": b"client.exchange()\n"}
    clients, planned, marks = [], [], []
    for pos, delay in enumerate((0, 1) if swap else (1, 0), 1):
        rid = name + str(pos)
        t = start + delay
        stamps = [t + 3, t + 5, t + 10 + delay]
        r = dict(rid=rid, body_sha256=rid, content_sha256="text", profile_sha256="profile",
                 ok=True, error_free=True, digest_match=True, assignment_match=True,
                 answer_correct=True, stream_id_consistent=True, prompt_tokens=371,
                 cached_tokens=hits[pos - 1], completion_tokens=192, reasoning_tokens=0,
                 start_ns=t, body_ns=t + 2, content_first_ns=stamps[0], content_last_ns=stamps[-1],
                 usage_ns=t + 12, done_ns=t + 13, eof_ns=t + 14, finish_ns=t + 15,
                 chunk_ns=stamps, chunks=3)
        if name in ("b51", "a43"):
            r["usage_samples"] = [[t + 2, 0]] + [[s, n] for s, n in zip(stamps, (6, 12, 192))]
        blobs[f"client-{pos}-exited.json"] = _encoded(dict(rid=rid, code=0, report=r))
        clients.append(dict(rid=rid, cached_tokens=r["cached_tokens"]))
        planned.append(dict(rid=rid, body_sha256=rid))
        marks.append({k: r[k + "_ns"] - start for k in
                      ("start", "body", "content_first", "content_last", "eof", "finish")})
    blobs["spent.json"] = _encoded(dict(clients=planned))
    for key, blob in blobs.items():
        files[root / "preserved" / key] = blob
    manifest = "".join(f"{sha256(b).hexdigest()}  preserved/{k}\n" for k, b in blobs.items()).encode()
    files[root / "preserved.sha256"] = manifest
    proof = None
    if ref:
        proof = json.loads(files[Path(ref) / "closed.json"])["proof"]
        files[root / "link.json"] = _encoded(dict(reference=ref, proof=proof))
    m = dict(leg=leg, authority="same", generation=name, operation=name, start_ns=start,
             finish_ns=start + 16, pair_ref=ref, pair_proof=proof, checks="same", success=True,
             confirmed_exits=2, return_ok=True, delivery=2, delivery_unknown=False, clients=clients,
             comparison_eligible=True, mode="parallel", hardware_trial=leg == "B",
             inventory=sha256(manifest).hexdigest(), accounting=dict(control_delivered=2),
             parallel=dict(client=dict(peak=2), content_overlap_observed=True,
                           marks_ns=marks, content=dict(overlap_ns=6)),
             cache=dict(usage=hits if usage is None else usage, cached_tokens=hits,
                        complete=True, conflict=False))
    cert = files[root / "measurements.json"] = files[root / "success-evidence.json"] = _encoded(m)
    files[root / "closed.json"] = _encoded(dict(leg=leg, operation=name, proof=sha256(cert).hexdigest(),
                                                spent=True, service_verified=True, slot_released=True,
                                                comparison_eligible=True))


def _pair(*, reverse=True, hits=(128, 64), **second):
    first, last = ("b51", "a43") if reverse else ("a42", "b48")
    files = {}
    _window(files, first, 100, hits)
    _window(files, last, 200, second.pop("other_hits", hits), ref=first, **second)
    checks = dict.fromkeys(("authority cache hardware operation order parallel "
                            "signatures success unique_clients").split(), True)
    files[Path(last) / "comparison.json"] = _encoded(dict(
        order="BA" if reverse else "AB", delta="B minus A", comparable=True, checks=checks,
        content_overlap_both=True, A="a43" if reverse else "a42", B="b51" if reverse else "b48"))
    return files


def _archive(files):
    return patch.object(Path, "read_bytes", lambda path: files[path])


class Reverse259(unittest.TestCase):
    def test_reverse_returns_a_then_b_and_aligns_silence_with_body_order(self):
        with _archive(_pair()):
            a, b = paired_reports(".", reverse=True)
            for name, (reports, rows) in (("a43", a), ("b51", b)):
                self.assertEqual([r["rid"] for r in reports], [name + "2", name + "1"])
                self.assertEqual([r["longest_ns"] for r in rows], [5, 6])
                self.assertEqual([r["usage_samples"][-1][1] for r in reports], [192, 192])
            with self.assertRaises(ValueError):
                extract(Path("b51"))  # The legacy extractor still requires 256.

    def test_old_pair_is_unchanged(self):
        with _archive(_pair(reverse=False, hits=(256, 256))):
            self.assertEqual(set(compare(".")), {"A42", "B48"})
        with _archive(_pair(reverse=False)), self.assertRaises(ValueError):
            compare(".")

    def test_rejects_mismatches_even_when_both_certificates_are_sealed(self):
        for change in (dict(other_hits=(64, 128)), dict(swap=True), dict(usage=(128, 65)),
                       dict(hits=(0, 64), usage=(False, 64)),
                       dict(hits=(0, 372)), dict(hits=(False, 64))):
            with self.subTest(change=change), _archive(_pair(**change)), self.assertRaises(ValueError):
                paired_reports(".", reverse=True)

    def test_rejects_substituted_link_and_comparison(self):
        for path, change in (
                ("a43/link.json", dict(reference="b49")), ("a43/link.json", dict(reference="b50")),
                ("a43/link.json", dict(proof="wrong")),
                ("a43/comparison.json", dict(order="AB")), ("a43/comparison.json", dict(delta="A minus B")),
                ("a43/comparison.json", dict(B="b49")), ("a43/comparison.json", dict(B="b50")),
                ("a43/comparison.json", dict(A="b51", B="a43"))):
            files = _pair()
            files[Path(path)] = _encoded(dict(json.loads(files[Path(path)]), **change))
            with self.subTest(path=path, change=change), _archive(files), self.assertRaises(ValueError):
                paired_reports(".", reverse=True)

    def test_rejects_changed_usage_with_original_manifest(self):
        files = _pair()
        path = Path("b51/preserved/client-2-exited.json")
        row = json.loads(files[path])
        row["report"]["usage_samples"][1][1] += 1
        files[path] = _encoded(row)
        with _archive(files), self.assertRaises(ValueError):
            paired_reports(".", reverse=True)

    @unittest.skipUnless(os.getenv("REVERSE259_ROOT"), "requires closed B51/A43 archives")
    def test_closed_pair(self):
        for reports, rows in paired_reports(os.environ["REVERSE259_ROOT"], reverse=True):
            self.assertLess(reports[0]["body_ns"], reports[1]["body_ns"])
            for report, row in zip(reports, rows, strict=True):
                self.assertEqual(row["events"], len(report["chunk_ns"]))
                self.assertTrue(report["usage_samples"])


if __name__ == "__main__":
    unittest.main()
