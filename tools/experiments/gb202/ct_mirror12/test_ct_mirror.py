# SPDX-License-Identifier: MIT
"""Проверка по публичной таблице и изменениям её копии в памяти."""
import csv
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ct_mirror as mirror


def rows_csv(rows):
    dst = io.StringIO(newline="")
    csv.writer(dst).writerows(rows)
    return dst.getvalue().encode()


def add_build(rows, builds):
    assert rows[0] == mirror.HEADER
    if isinstance(builds, str):
        builds = [builds] * 4
    assert len(rows) == 5 and len(builds) == 4
    out = [mirror.NEW_HEADER]
    for row, ident in zip(rows[1:], builds):
        assert len(row) == len(mirror.HEADER)
        out.append(row + [ident])
    return rows_csv(out)


def new_table(raw, builds):
    return add_build(list(csv.reader(raw.decode("utf-8").splitlines())), builds)


def shift_table(raw, delta):
    rows = list(csv.reader(raw.decode("utf-8").splitlines()))
    out = [rows[0]]
    for row in rows[1:]:
        row = list(row)
        n = int(row[2])
        seconds = float(row[3]) + delta
        row[3] = repr(seconds)
        if row[1] == "steady":
            row[5] = repr(float(row[4]) + seconds)
        row[9] = repr(n * mirror.MAC / 1e12 / seconds)
        row[10] = repr(seconds * 1e6 / n)
        out.append(row)
    return rows_csv(out)


class TestMirror(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = Path("docs/gb202-livect10-20261219.csv").read_bytes()
        cls.ct = mirror.read_pair(cls.raw, "CT")
        # Синтетика. Если роли меняются, а времена остаются на своих местах,
        # разность меняет знак, отношение скоростей становится обратным.
        cls.flipped = cls.raw.translate(bytes.maketrans(b"CT", b"TC"))

    def test_published(self):
        for window, ratio, delta in (("job", 88.746694241, 30.693261951),
                                     ("steady", 84.719006318, 36.706532642)):
            r, d = mirror.metrics(self.ct, window)
            self.assertAlmostEqual(r, ratio)
            self.assertAlmostEqual(d, delta)

    def test_window_shift_is_separate_from_mode_and_position(self):
        # T costs 3 us, running second costs 5 us. Only the window offsets differ.
        ct = {(m, w): 100 + (8 if m == "T" else 0)
              for m in "CT" for w in mirror.INTERVALS}
        offsets = {"job": 11, "steady": -7}
        tc = {(m, w): 100 + offsets[w] + (3 if m == "T" else 5)
              for m in "CT" for w in mirror.INTERVALS}
        for window, _, center, position in mirror.compare(ct, tc):
            self.assertEqual((center, position), (3, 5))
            self.assertEqual(mirror.mean_shift(ct, tc, window), offsets[window])
            self.assertEqual(mirror.mean_shift(tc, ct, window), -offsets[window])

    def test_position_only(self):
        tc = {key: value + 11 for key, value in mirror.read_pair(self.flipped, "TC").items()}
        for window, pp, center, position in mirror.compare(self.ct, tc):
            ratio, delta = mirror.metrics(self.ct, window)
            self.assertAlmostEqual(pp, 100 + 100 * delta / tc["T", window] - ratio)
            self.assertGreater(pp, 0)
            self.assertAlmostEqual(center, 0)
            self.assertAlmostEqual(position, delta)

    def test_mode_only_with_common_drift(self):
        tc = {key: value + 11 for key, value in self.ct.items()}
        for window, pp, center, position in mirror.compare(self.ct, tc):
            self.assertAlmostEqual(center, mirror.metrics(self.ct, window)[1])
            self.assertAlmostEqual(position, 0)
            self.assertGreater(pp, 0)

    def test_timing_warmup(self):
        for attempts in (1, mirror.WARMUP, mirror.WARMUP + 1):
            # Keep all derived fields and the steady subset internally consistent.
            rows = list(csv.reader(self.flipped.decode().splitlines()))
            for row, n in zip(rows[1:3], (attempts, 1)):
                seconds = float(row[3])
                row[2], row[8] = str(n), str(n * 61440)
                row[9] = str(n * mirror.MAC / 1e12 / seconds)
                row[10] = str(seconds * 1e6 / n)
            dst = io.StringIO(newline="")
            csv.writer(dst).writerows(rows)
            raw = dst.getvalue().encode()
            with self.subTest(attempts=attempts):
                if attempts <= mirror.WARMUP:
                    with self.assertRaisesRegex(ValueError, "NSTEP"):
                        mirror.read_pair(raw, "TC")
                else:
                    self.assertIn(("T", "job"), mirror.read_pair(raw, "TC"))

    def test_scaled_counts(self):
        # Удвоение объёма работы в обоих режимах сохраняет T/C и делит D пополам.
        dst = io.StringIO(newline="")
        writer = csv.writer(dst)
        reader = csv.reader(self.raw.decode().splitlines())
        writer.writerow(next(reader))
        rows = list(reader)
        for row in rows[2:] + rows[:2]:
            for index in (2, 8):
                row[index] = str(int(row[index]) * 2)
            row[9], row[10] = str(float(row[9]) * 2), str(float(row[10]) / 2)
            writer.writerow(row)
        tc = mirror.read_pair(dst.getvalue().encode(), "TC")
        for window, pp, center, position in mirror.compare(self.ct, tc):
            d = mirror.metrics(self.ct, window)[1]
            self.assertAlmostEqual(pp, 0)
            self.assertAlmostEqual(center, 0.75 * d)
            self.assertAlmostEqual(position, 0.25 * d)

    def test_reject(self):
        with self.assertRaises(ValueError):
            mirror.read_pair(self.flipped, "CT")
        header, c1, c2, t1, t2 = self.raw.splitlines()
        replay = mirror.read_pair(b"\n".join((header, t1, t2, c1, c2)), "TC")
        with self.assertRaises(ValueError):
            list(mirror.compare(self.ct, replay))
        with self.assertRaises(ValueError):
            list(mirror.compare(self.ct, mirror.read_pair(self.flipped, "TC")))
        for bad in (self.raw, self.flipped + b"\n", self.flipped.split(b"\nC,")[0],
                    *(self.flipped.replace(a, b) for a, b in (
                        (b"32212254720", b"32212254721"), (b"26438,", b"26437,"),
                        (b"2.003986951", b"1.99"), (b"5.96172973", b"6.00"),
                        (b",80,", b",16,"), (b"3.957742779", b"3.96"),
                        (b"133.07792267714032", b"nan"), (b"242.05558722275808", b"0")))):
            with self.subTest(row=bad[:140]):
                self.assertNotEqual(bad, self.flipped)
                with self.assertRaises(ValueError):
                    mirror.read_pair(bad, "TC")


class TestNewMirror(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = Path("docs/gb202-livect10-20261219.csv").read_bytes()
        cls.flipped = cls.raw.translate(bytes.maketrans(b"CT", b"TC"))
        cls.ct_raw = new_table(shift_table(cls.raw, 0.005), "build-101")
        cls.tc_raw = new_table(shift_table(cls.flipped, 0.006), "build-101")
        cls.ct, cls.ct_build = mirror.read_new_pair(cls.ct_raw, "CT")
        cls.tc, cls.tc_build = mirror.read_new_pair(cls.tc_raw, "TC")

    def test_new_pair_and_contrast(self):
        self.assertEqual(self.ct_build, self.tc_build)
        rows = list(mirror.compare_new(self.ct, self.ct_build, self.tc, self.tc_build))
        self.assertEqual([row[0] for row in rows], ["job", "steady"])
        for window, pp, center, position in rows:
            r1, d1 = mirror.metrics(self.ct, window)
            r2, d2 = mirror.metrics(self.tc, window)
            self.assertAlmostEqual(pp, r2 - r1)
            self.assertAlmostEqual(center, (d1 + d2) / 2)
            self.assertAlmostEqual(position, (d1 - d2) / 2)

    def test_position_and_mode_contrast(self):
        position_tc = {}
        for window in mirror.INTERVALS:
            position_tc["C", window] = self.ct["T", window] + 11
            position_tc["T", window] = self.ct["C", window] + 11
        drift_tc = {key: value + 11 for key, value in self.ct.items()}
        for window, pp, center, position in mirror.compare_new(
                self.ct, self.ct_build, position_tc, self.ct_build):
            _, delta = mirror.metrics(self.ct, window)
            self.assertAlmostEqual(center, 0)
            self.assertAlmostEqual(position, delta)
            self.assertGreater(pp, 0)
        for window, pp, center, position in mirror.compare_new(
                self.ct, self.ct_build, drift_tc, self.ct_build):
            _, delta = mirror.metrics(self.ct, window)
            self.assertAlmostEqual(center, delta)
            self.assertAlmostEqual(position, 0)
            self.assertGreater(pp, 0)

    def test_build_mismatch_and_missing(self):
        with self.assertRaisesRegex(ValueError, "идентификатор"):
            list(mirror.compare_new(self.ct, self.ct_build, self.tc, "other"))
        with self.assertRaisesRegex(ValueError, "идентификатор"):
            mirror.read_new_pair(
                new_table(shift_table(self.raw, 0.005), ["a", "a", "b", "b"]), "CT")
        with self.assertRaisesRegex(ValueError, "идентификатор"):
            mirror.read_new_pair(new_table(self.raw, ""), "CT")
        with self.assertRaisesRegex(ValueError, "заголовок"):
            mirror.read_new_pair(self.raw, "CT")

    def test_build_is_one_printable_identifier(self):
        for bad in ("  ", "version ", "a\nb", "\x00"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "идентификатор"):
                mirror.read_new_pair(new_table(self.raw, bad), "CT")

    def test_reused_single_stage(self):
        baseline = mirror.read_pair(self.raw, "CT")
        for source in (baseline, self.ct):
            mixed = self.tc.copy()
            for window in mirror.INTERVALS:
                mixed["T", window] = source["C", window]
            with self.assertRaisesRegex(ValueError, "совпадение"):
                list(mirror.compare_new(self.ct, self.ct_build, mixed, self.tc_build))

    def test_new_table_checks_remain(self):
        base = new_table(self.raw, "build-101")
        for bad in (base.replace(b"32212254720", b"32212254721"),
                    base.replace(b",80,", b",16,"),
                    base.replace(b"242.05558722275808", b"0")):
            with self.subTest(row=bad[:140]):
                with self.assertRaises(ValueError):
                    mirror.read_new_pair(bad, "CT")

    def test_old_control_and_permutation_rejected(self):
        old_times, old_build = mirror.read_new_pair(new_table(self.raw, "build-101"), "CT")
        with self.assertRaisesRegex(ValueError, "LIVECT10"):
            list(mirror.compare_new(old_times, old_build, self.tc, self.tc_build))
        old_tc, old_tc_build = mirror.read_new_pair(new_table(self.flipped, "build-101"), "TC")
        with self.assertRaisesRegex(ValueError, "LIVECT10"):
            list(mirror.compare_new(self.ct, self.ct_build, old_tc, old_tc_build))
        crossed = {
            ("C", "job"): old_times["C", "steady"],
            ("T", "job"): old_times["T", "steady"],
            ("C", "steady"): old_times["C", "job"],
            ("T", "steady"): old_times["T", "job"],
        }
        with self.assertRaisesRegex(ValueError, "LIVECT10"):
            list(mirror.compare_new(crossed, old_build, self.tc, self.tc_build))
        rows = list(csv.reader(self.flipped.decode("utf-8").splitlines()))
        permuted = [rows[0], rows[3], rows[4], rows[1], rows[2]]
        ptimes, pbuild = mirror.read_new_pair(add_build(permuted, "build-101"), "CT")
        with self.assertRaisesRegex(ValueError, "LIVECT10"):
            list(mirror.compare_new(ptimes, pbuild, self.tc, self.tc_build))
        with self.assertRaises(ValueError):
            list(mirror.compare_new(self.ct, self.ct_build, self.ct, self.ct_build))

    def test_modes_keep_their_own_start(self):
        rows = list(csv.reader(self.ct_raw.decode("utf-8").splitlines()))
        for row in rows[1:]:
            if row[0] == "T" and row[1] == "steady":
                row[4] = repr(float(row[4]) + 0.02)
                row[5] = repr(float(row[5]) + 0.02)
        times, build = mirror.read_new_pair(rows_csv(rows), "CT")
        self.assertEqual(times, self.ct)
        self.assertEqual(build, self.ct_build)

    def test_old_interface_unchanged(self):
        self.assertIn(("C", "job"), mirror.read_pair(self.raw, "CT"))
        with self.assertRaisesRegex(ValueError, "LIVECT10"):
            mirror.read_pair(self.raw.replace(b"242.05558722275808", b"242.05558722275809"), "CT")
        with self.assertRaisesRegex(ValueError, "LIVECT10"):
            mirror.read_pair(self.ct_raw, "CT")
        with self.assertRaisesRegex(ValueError, "заголовок"):
            mirror.read_pair(self.ct_raw, "TC")


if __name__ == "__main__":
    unittest.main()
