# SPDX-License-Identifier: MIT
"""Проверка по публичной таблице и изменениям её копии в памяти."""
import csv
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ct_mirror as mirror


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


if __name__ == "__main__":
    unittest.main()
