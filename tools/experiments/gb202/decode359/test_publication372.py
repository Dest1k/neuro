# SPDX-License-Identifier: MIT
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.decode359.publication372 import Read, linked_lag, publication


class PublicationTests(unittest.TestCase):
    old = Read("outputs", "run1", "m", 10, 10, 90)
    new = Read("outputs", "run1", "m", 20, 20, 91)

    def test_two_indistinguishable_schedules(self):
        for event in (5, 11):
            published, visible = 11, 12
            self.assertLessEqual(event, published)
            self.assertEqual([90 + int(t >= published) for t in (10, 20)], [90, 91])
            self.assertEqual(linked_lag(self.old, self.new, visible_ns=visible,
                                        clock="m"), (0, None))
        self.assertGreater(12 - 5, 12 - 10)

    def test_delivery_before_publication_is_possible(self):
        self.assertEqual(linked_lag(self.old, self.new, visible_ns=8, clock="m"), (0, None))
        self.assertIsNone(linked_lag(self.old, self.new, visible_ns=8, clock="m",
                                     max_publish_ns=1))
        self.assertEqual(linked_lag(self.old, self.new, visible_ns=25, clock="m",
                                    max_publish_ns=6), (5, 21))

    def test_uncertain_sample_time_and_nonzero_baseline(self):
        first = replace(self.old, start_ns=7)
        second = replace(self.new, start_ns=19, count=93)
        self.assertEqual(publication(first, second), (3, 7, 20))
        self.assertEqual(linked_lag(first, second, visible_ns=12, clock="m",
                                    max_publish_ns=0), (0, 5))

    def test_unusable_read_or_unrelated_series(self):
        for bad in (dict(clock=""), dict(generation="run2"), dict(series="tokens"),
                    dict(count=True), dict(count=90), dict(count=2), dict(end_ns=19),
                    dict(start_ns=8), dict(start_ns=-1), dict(count=91.0)):
            self.assertIsNone(publication(self.old, replace(self.new, **bad)))
        self.assertIsNone(publication(None, self.new))
        self.assertIsNone(linked_lag(self.old, self.new, visible_ns=21, clock="x"))
        for invalid in (-1, True, 2.5):
            self.assertIsNone(linked_lag(self.old, self.new, visible_ns=21,
                                         clock="m", max_publish_ns=invalid))

    def test_all_orders_with_known_delay_limit(self):
        for event in range(21):
            for published in range(max(event, 10), 21):
                for visible in range(event, 25):
                    low, high = linked_lag(self.old, self.new, visible_ns=visible,
                                           clock="m", max_publish_ns=published-event)
                    self.assertLessEqual(low, visible-event)
                    self.assertGreaterEqual(high, visible-event)
