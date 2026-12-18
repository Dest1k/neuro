"""Replay only the synthetic CPU fixtures. Mutations never change saved inputs."""

import copy
import sys
import unittest
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from experiments.gb202.gapcover import diagnose, load, read_record

SAMPLES = ROOT / "docs" / "gb202-gap-cover-20261218"


def rebuild(data, raw):
    # Negative controls may change lengths. Keep offsets valid to test deeper checks.
    data["sha256"] = sha256(raw).hexdigest()
    for d in data["drains"]:
        pos = raw.find(f"NDRAIN2 {d['sequences']['0']} ".encode())
        if pos != -1:
            d["reads"]["0"] = read_record(
                raw, raw.index(b"\n", pos) + 1, d["reads"]["0"]["read_ns"]
            )
    return raw


def line(raw, prefix):
    return next(x for x in raw.splitlines(keepends=True) if x.startswith(prefix))


class Gap(unittest.TestCase):
    def setUp(self):
        self.d, self.b, self.id = load(SAMPLES / "done")

    def reject(self, why, raw=None):
        if raw is not None:
            self.b = rebuild(self.d, raw)
        with self.assertRaisesRegex((ValueError, RuntimeError), why):
            diagnose(self.d, self.b, self.id)

    def test_adjacent(self):
        r = diagnose(self.d, self.b, self.id)
        a, b, c, z = r["windows"]
        self.assertEqual(
            [x["state"] for x in (a, b, c, z)],
            ["no_grant", "no_grant", "returned", "open"],
        )
        self.assertEqual([x["observed_seq"] for x in (a, b, c, z)], [3, 5, 7, 15])
        self.assertEqual([x["ack_tiles"] for x in (a, b, c, z)], [61440] * 3 + [122880])
        self.assertEqual([x["done_ns"] for x in (a, b, z)], [None] * 3)
        self.assertEqual(a["gap_ns"], b["arrive_ns"] - a["end_ns"])
        self.assertEqual(c["done_from_end_ns"], z["previous_done_ns"] - c["end_ns"])
        self.assertEqual(c["resume_seq"], 14)
        self.assertEqual(len(r["holds"]), 2)
        self.assertEqual(r["holds"][0]["ack_ns"], a["ack_ns"])
        self.assertEqual(r["holds"][0]["until_ns"], c["grant_write_ns"])
        self.assertLessEqual(r["holds"][0]["max_gap_ns"], 200_000_000)

    def test_grant_without_callback(self):
        r = diagnose(*load(SAMPLES / "grant"))
        _a, _b, c, z = r["windows"]
        self.assertEqual(c["state"], "grant_no_completion")
        self.assertEqual(c["first_grant_seq"], 14)
        self.assertIsNone(c["done_ns"])
        self.assertEqual(c["ack_tiles"], z["ack_tiles"])
        self.assertEqual(c["previous_done_ns"], z["previous_done_ns"])
        self.assertEqual(len(r["holds"]), 2)

    def test_equal_or_late_finish(self):
        done = int(line(self.b, b"NRESUME1 14 ").split()[2])
        for offset in (0, -1):
            self.d["drains"][-1]["request_in_ns"] = done + offset
            r = diagnose(self.d, self.b, self.id)["windows"][2]
            self.assertEqual(
                (r["state"], r["uncredited_done_ns"]), ("grant_no_completion", done)
            )
            self.assertIsNone(r["done_ns"])

    def test_growth_between_arrival_and_late_completion(self):
        prefix = b"NRESUME1 14 "
        done = int(line(self.b, prefix).split()[2])
        self.d["drains"][-1]["request_in_ns"] = done - 2
        sample = f"NPROG1 {done - 1} 122880 1000\n".encode()
        self.reject("growth before completion", self.b.replace(prefix, sample + prefix))

    def test_serial_progress_cannot_precede_its_resume(self):
        resume = line(self.b, b"NRESUME1 14 ")
        head, tail = self.b.split(resume)
        first, rest = tail.split(b"\n", 1)
        for stamp in (first.split()[1], resume.split()[2]):
            with self.subTest(stamp=stamp):
                shifted = first.replace(first.split()[1], stamp)
                self.reject(
                    "growth before completion", head + shifted + b"\n" + resume + rest
                )

    def test_identity_types_are_strict(self):
        self.d["identity"][0] = False
        self.reject("wrong worker")

    def test_epoch_types_are_strict(self):
        self.d["frames"][1]["epoch"] = True
        self.reject("crossed ingress")

    def test_late_completion_without_counter_growth(self):
        done = int(line(self.b, b"NRESUME1 14 ").split()[2])
        self.d["drains"][-1]["request_in_ns"] = done
        self.reject(
            "completion without counter growth", self.b.replace(b" 122880 ", b" 61440 ")
        )

    def test_open_grant_growth_exactly_at_horizon(self):
        self.d, self.b, self.id = load(SAMPLES / "grant")
        self.d["drains"].pop()
        self.d["through_ns"] = self.d["frames"].pop()["start_ns"]
        sample = f"NPROG1 {self.d['through_ns']} 122880 1000\n".encode()
        self.reject(
            "growth without completion", self.b.split(b"NDRAIN2 15 ")[0] + sample
        )

    def test_progress_only_after_arrival_does_not_count(self):
        done = int(line(self.b, b"NRESUME1 14 ").split()[2])
        self.d["drains"][-1]["request_in_ns"] = done + 1
        self.reject("no matching in-gap progress")

    def test_no_next_ingress(self):
        self.d["drains"].pop()
        self.d["through_ns"] = self.d["frames"].pop()["start_ns"]
        b = self.b.split(b"NDRAIN2 15 ")[0]
        r = diagnose(self.d, rebuild(self.d, b), self.id)["windows"][-1]
        self.assertEqual((r["state"], r["done_ns"], r["gap_ns"]), ("open", None, None))
        self.assertGreater(r["uncredited_done_ns"], r["grant_ns"])

    def test_wrong_pid(self):
        self.id[1] += 1
        self.reject("wrong worker")

    def test_wrong_generation(self):
        self.reject(
            "inconsistent compute evidence",
            self.b.replace(self.id[2].encode(), b"g" * 32),
        )

    def test_wrong_epoch(self):
        self.d["frames"][3]["epoch"] += 1
        self.reject("crossed ingress")

    def test_seq_hole(self):
        self.d["frames"].pop(2)
        self.reject("inconsistent compute evidence")

    def test_renewal_cannot_cover_exact_ack(self):
        self.reject(
            "missing required ACK 5", self.b.replace(line(self.b, b"NDRAIN2 5 "), b"")
        )

    def test_short_optional_renewal(self):
        raw = self.b.replace(line(self.b, b"NDRAIN2 6 "), b"")
        r = diagnose(self.d, rebuild(self.d, raw), self.id)
        self.assertNotIn(6, r["holds"][0]["observed_seqs"])
        self.assertEqual(r["windows"][1]["observed_seq"], 5)

    def test_long_renewal_hole(self):
        b = self.b
        for seq in range(8, 14):
            b = b.replace(line(b, f"NDRAIN2 {seq} ".encode()), b"")
        self.reject("uncovered acknowledged HOLD", b)

    def test_wrong_read(self):
        a, b = self.d["drains"][:2]
        b["reads"] = a["reads"]
        self.reject("wrong drain read")

    def test_missing_read(self):
        self.d["drains"][1]["reads"] = {}
        self.reject("missing drain read")

    def test_early_read(self):
        self.d["drains"][1]["reads"]["0"]["read_ns"] = 0
        self.reject("wrong drain read time")

    def test_changed_ack_tiles(self):
        entry = line(self.b, b"NDRAIN2 5 ")
        self.reject(
            "inconsistent compute evidence",
            self.b.replace(entry, entry.replace(b" 61440 ", b" 122880 ")),
        )

    def test_changed_work_submission(self):
        entry = line(self.b, b"NDRAIN2 5 ")
        fields = entry.split()
        fields[4] = str(int(fields[4]) + 1).encode()
        self.reject(
            "inconsistent compute evidence",
            self.b.replace(entry, b" ".join(fields) + b"\n"),
        )

    def test_invisible_between_arrival_and_ack(self):
        t = self.d["drains"][1]["request_in_ns"] + 1
        tag = b"NDRAIN2 5 "
        self.reject(
            "activity or loss inside HOLD",
            self.b.replace(tag, f"NPROG1 {t} 61440 1000\n".encode() + tag),
        )

    def test_between_broadcast_and_local_write(self):
        t = self.d["frames"][-2]["start_ns"]
        tag = b"NRESUME1 14 "
        self.reject(
            "activity or loss inside HOLD",
            self.b.replace(tag, f"NPROG1 {t} 61440 1000\n".encode() + tag),
        )

    def test_progress_hole(self):
        a, z = self.b.split(b"NDRAIN2 8 ")
        mid, tail = z.split(b"NDRAIN2 13 ")
        mid = b"".join(
            entry
            for entry in mid.splitlines(keepends=True)
            if not entry.startswith(b"NPROG")
        )
        self.reject(
            "missing HOLD coverage", a + b"NDRAIN2 8 " + mid + b"NDRAIN2 13 " + tail
        )

    def test_wrong_previous(self):
        entry = line(self.b, b"NRESUME1 14 ")
        self.reject(
            "inconsistent compute evidence",
            self.b.replace(entry, entry.rsplit(b" ", 1)[0] + b" 0\n"),
        )

    def test_no_growth(self):
        self.reject(
            "no matching in-gap progress", self.b.replace(b" 122880 ", b" 61440 ")
        )

    def test_duplicate_resume(self):
        entry = line(self.b, b"NRESUME1 14 ")
        self.reject(
            "inconsistent compute evidence", self.b.replace(entry, entry + entry)
        )

    def test_early_grant(self):
        self.d["drains"][2]["request_end_ns"] += 40_000_000
        self.reject("invalid idle grant")

    def test_grant_before_local_write(self):
        entry = line(self.b, b"NRESUME1 14 ")
        old = entry.split()[3]
        t = self.d["frames"][-2]["start_ns"]
        self.reject("wrong resume provenance", self.b.replace(old, str(t).encode()))

    def test_truncated(self):
        self.reject("incomplete or changed stream", self.b[:-1])

    def test_lost_output(self):
        self.b = self.b.replace(b" 61440 ", b" 61441 ", 1)
        self.reject("changed stream")

    def test_heartbeat_gap(self):
        self.d["through_ns"] += 350_000_000
        self.reject("uncovered tail")

    def test_impossible_progress_at_horizon(self):
        raw = self.b + f"NPROG1 {self.d['through_ns']} 122880 1000\n".encode()
        self.reject("activity or loss inside HOLD", raw)

    def test_duplicate_work_time_without_resume(self):
        self.reject(
            "inconsistent compute evidence",
            self.b.replace(line(self.b, b"NRESUME1 14 "), b""),
        )

    def test_incomplete_worker_stamp(self):
        self.d["frames"][1]["writes"]["0"][0] = self.d["frames"][1]["end_ns"] + 1
        self.reject("wrong projection")

    def test_no_read_digest(self):
        del self.d["drains"][1]["reads"]["0"]["line_sha256"]
        self.reject("wrong drain read")

    def test_grant_renewal_carries_completion(self):
        # Earlier positive command preceding the one that generated NRESUME1.
        old = self.d["frames"][-2]
        f = copy.deepcopy(old)
        stamp = old["start_ns"] - 2_000_000
        f.update(
            start_ns=stamp,
            end_ns=stamp + 2,
            writes={"0": [stamp, stamp + 1]},
            sequences={"0": 14},
        )
        self.d["frames"].insert(-2, f)
        self.d["frames"][-2]["sequences"] = {"0": 15}
        self.d["frames"][-1]["sequences"] = {"0": 16}
        self.d["drains"][-1]["sequences"] = {"0": 16}
        b = self.b.replace(b"NRESUME1 14 ", b"NRESUME1 15 ").replace(
            b"NDRAIN2 15 ", b"NDRAIN2 16 "
        )
        r = diagnose(self.d, rebuild(self.d, b), self.id)["windows"][2]
        self.assertEqual(
            (r["state"], r["first_grant_seq"], r["resume_seq"]), ("returned", 14, 15)
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
