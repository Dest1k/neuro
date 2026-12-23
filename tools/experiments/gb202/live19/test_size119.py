"""Synthetic inventory pagination at the existing four-rank proof limit."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from size119 import LIMIT, inventory_pages, restore_inventory


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def make_items(count, ranks=4):
    items = {}
    for rank in range(ranks):
        work = "w25data" if rank == 0 else f"w25data{rank}"
        for index in range(1, count + 1):
            items[f"{work}/proof-{index}.b64"] = [
                0, index, 0o100600, 0, 0, 1, 10000, 1, 1, "0" * 64]
    return items


class Size119Tests(unittest.TestCase):
    def test_maximum_four_rank_inventory_pages_round_trip_under_limit(self):
        items = make_items(2048)
        self.assertGreater(len(encoded(items)), 800000)
        pages = list(inventory_pages(items))
        self.assertEqual(len(pages), 8)
        self.assertTrue(all(len(encoded(page)) < LIMIT for page in pages))
        self.assertEqual(pages[0]["item_offset"], 0)
        self.assertEqual(pages[-1]["next_item_offset"], None)
        self.assertEqual({page["inventory"] for page in pages},
                         {pages[0]["inventory"]})
        self.assertEqual(restore_inventory(pages), items)

    def test_empty_boundary_and_small_actual_shape(self):
        for count, expected in ((0, 1), (1, 1), (41, 1), (1024, 1), (1025, 2)):
            with self.subTest(count=count):
                items = make_items(count, ranks=1)
                pages = list(inventory_pages(items))
                self.assertEqual(len(pages), expected)
                self.assertEqual(restore_inventory(pages), items)

    def test_missing_duplicate_and_out_of_order_pages_are_rejected(self):
        original = list(inventory_pages(make_items(1100, ranks=1)))
        cases = [original[:1], [original[1], original[0]],
             [original[0], original[0], original[1]], original + [original[-1]]]
        for pages in cases:
            with self.subTest(pages=len(pages)), self.assertRaises(ValueError):
                restore_inventory(pages)

    def test_cross_page_key_order_is_rejected(self):
        items = {"b": [1], "a": [2]}
        digest = hashlib.sha256(encoded(items)).hexdigest()
        pages = [
            dict(item_offset=0, items={"b": [1]}, item_total=2,
                 next_item_offset=1, inventory=digest),
            dict(item_offset=1, items={"a": [2]}, item_total=2,
                 next_item_offset=None, inventory=digest),
        ]
        with self.assertRaisesRegex(ValueError, "key order"):
            restore_inventory(pages)

    def test_inserted_empty_page_is_rejected(self):
        original = list(inventory_pages(make_items(1, ranks=1)))
        empty = dict(original[0], items={}, next_item_offset=0)
        with self.assertRaises(ValueError):
            restore_inventory([empty, *original])

    def test_changed_inventory_or_page_is_rejected(self):
        original = list(inventory_pages(make_items(1025, ranks=1)))
        for change in ("inventory", "items", "item_offset", "next_item_offset", "item_total"):
            with self.subTest(change=change):
                pages = deepcopy(original)
                if change == "inventory":
                    pages[0][change] = "f" * 64
                elif change == "items":
                    pages[0][change]["w25data/proof-1.b64"][9] = "f" * 64
                elif change == "next_item_offset":
                    pages[0][change] += 1
                else:
                    pages[0][change] += 1
                with self.assertRaises(ValueError):
                    restore_inventory(pages)

    def test_oversize_single_entry_fails_instead_of_truncation(self):
        items = {"proof": "x" * 800000}
        with self.assertRaisesRegex(ValueError, "single page"):
            list(inventory_pages(items))
        with self.assertRaises(ValueError):
            restore_inventory([])


if __name__ == "__main__":
    unittest.main()
