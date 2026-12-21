"""Direct free-VRAM source checks with synthetic NVML only."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from memory_source import GAP_NS, _Mem2, read_free, require_fresh
from retirement import _Poll


class FakeNVML:
    def __init__(self, values=None, rc=0, version=None):
        self.values = values or {}
        self.rc = rc
        self.version = version
        self.calls = []

    def __call__(self, device, memory):
        index = device.value - 1
        self.calls.append(index)
        if self.version is not None:
            memory._obj.version = self.version
        else:
            memory._obj.version = (2 << 24) | 40
        total, reserved, free, used = self.values.get(index, (10000, 1000, 4000, 5000))
        memory._obj.total = total
        memory._obj.reserved = reserved
        memory._obj.free = free
        memory._obj.used = used
        return self.rc


class MemorySourceTests(unittest.TestCase):
    def test_direct_free_reserve_dates_and_no_compute_context(self):
        clock = iter((0, 1000, 2000, 3000))
        poll = _Poll("sample", 0, 0)
        fake = FakeNVML({0: (10000, 1000, 4000, 5000), 1: (12000, 2000, 5000, 5000)})
        first = read_free(0, poll, fake, lambda: next(clock))
        second = read_free(1, poll, fake, lambda: next(clock))
        self.assertEqual((first["free_bytes"], first["reserved_bytes"]), (4000, 1000))
        self.assertEqual((second["free_bytes"], second["reserved_bytes"]), (5000, 2000))
        self.assertEqual((first["begin_ns"], first["end_ns"]), (0, 1000))
        self.assertEqual((second["begin_ns"], second["end_ns"]), (2000, 3000))
        self.assertEqual(fake.calls, [0, 1])
        self.assertEqual(poll.snapshot()["max_api"], "nvmlDeviceGetMemoryInfo_v2")
        require_fresh(first, second)
        require_fresh(None, first)

    def test_bad_rc_version_identity_and_reserve_rejected(self):
        cases = (
            FakeNVML(rc=1),
            FakeNVML(version=1),
            FakeNVML({0: (9000, 0, 4000, 5000)}),
            FakeNVML({0: (10000, 10000, 0, 0)}),
            FakeNVML({0: (10000, 1000, 4000, 1000)}),
        )
        for fake in cases:
            with self.subTest(fake=fake):
                with self.assertRaises(ValueError):
                    read_free(0, _Poll("sample", 0, 0), fake, iter((0, 1)).__next__)

    def test_freshness_boundaries_and_no_stale_reuse(self):
        base = dict(begin_ns=0, end_ns=GAP_NS)
        require_fresh(None, base)
        with self.assertRaises(ValueError):
            require_fresh(None, dict(base, end_ns=GAP_NS + 1))
        previous = dict(begin_ns=0, end_ns=1)
        require_fresh(previous, dict(begin_ns=2, end_ns=GAP_NS))
        with self.assertRaises(ValueError):
            require_fresh(previous, dict(begin_ns=2, end_ns=GAP_NS + 1))
        with self.assertRaises(ValueError):
            require_fresh(previous, dict(begin_ns=1, end_ns=GAP_NS))
        with self.assertRaises(ValueError):
            require_fresh(previous, dict(begin_ns=0, end_ns=1))
        poll = _Poll("sample", 0, 0)
        fake = FakeNVML()
        first = read_free(0, poll, fake, iter((0, 1)).__next__)
        fake.values[0] = (10000, 1000, 6000, 3000)
        second = read_free(0, poll, fake, iter((2, 3)).__next__)
        self.assertEqual((first["free_bytes"], second["free_bytes"]), (4000, 6000))
        self.assertEqual(fake.calls, [0, 0])


if __name__ == "__main__":
    unittest.main()
