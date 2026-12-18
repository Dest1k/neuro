"""Offline checks for synthetic paired scene controls."""
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from vision_scenes import scenes


@unittest.skipUnless(find_spec("PIL") and find_spec("numpy"), "scenes require Pillow and NumPy")
class SceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PIL import Image, ImageChops
        cls.image = Image
        cls.chops = ImageChops
        cls.rows = {n: list(scenes(n)) for n in (64, 576)}

    def test_inventory_and_pixel_scale(self):
        for size, rows in self.rows.items():
            self.assertEqual(len(rows), 8)
            self.assertEqual(len({r[2] for r in rows}), 8)
            for family, variant, data, question, answer in rows:
                im = self.image.open(BytesIO(data))
                self.assertEqual((im.format, im.mode, im.size), ("PNG", "RGB", (size, size)))
                self.assertFalse(im.info)
                self.assertNotIn(answer, question.split())
                self.assertRegex(answer, r"^[A-Z0-9]+$")
                self.assertTrue(all(hi - lo > 100 for lo, hi in im.getextrema()))
        for small, large in zip(self.rows[64], self.rows[576]):
            self.assertEqual(small[:2] + small[3:], large[:2] + large[3:])
            down = self.image.open(BytesIO(large[2])).resize((64, 64), self.image.Resampling.LANCZOS)
            self.assertEqual(down.tobytes(), self.image.open(BytesIO(small[2])).tobytes())

    def test_pair_only_changes_target(self):
        # Allowed change regions on a 64-pixel grid, including resampling support.
        regions = {
            "scan": ((15, 21, 50, 49), ("27", "84")),
            "board": ((27, 1, 44, 16), ("U3", "U7")),
            "document": ((38, 32, 59, 49), ("14", "26")),
            "photo": ((9, 15, 55, 62), ("RED", "BLUE")),
        }
        for size, rows in self.rows.items():
            for family, (region, keys) in regions.items():
                a, b = [row for row in rows if row[0] == family]
                self.assertEqual((a[1], b[1]), ("a", "b"))
                self.assertEqual(a[3], b[3])
                self.assertEqual((a[4], b[4]), keys)
                imgs = [self.image.open(BytesIO(row[2])) for row in (a, b)]
                delta = self.chops.difference(*imgs)
                left, top, right, bottom = delta.getbbox()
                x0, y0, x1, y1 = [v * (size // 64) for v in region]
                self.assertTrue(x0 <= left < right <= x1 and y0 <= top < bottom <= y1)
                self.assertGreater(max(hi for _, hi in delta.getextrema()), 100)
                if family == "photo":
                    for im, channel in zip(imgs, (0, 2)):
                        rgb = im.getpixel((size // 2, size // 2))
                        self.assertEqual(rgb[channel], max(rgb))

    def test_repeated_builds_match(self):
        self.assertTrue(self.rows[64] == list(scenes(64)))

    def test_bad_sizes(self):
        for value in (0, 1, 32, 64.0, False, 1024):
            with self.assertRaises(ValueError):
                list(scenes(value))


if __name__ == "__main__":
    unittest.main()
