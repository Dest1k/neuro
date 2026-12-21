"""CPU-only replay of paired, alternating memory reads in MEMORY7."""
import ctypes as C
import statistics
import unittest

# Each row represents one round. The pair is (original ns, v2 ns) per GPU.
PAIRS = (
    ((19477, 12041), (10185, 11693), (10763, 9458), (9402, 10077)),
    ((10146, 13565), (10361, 10224), (9656, 9573), (9512, 9392)),
    ((12047, 9588), (9504, 9689), (8709, 8524), (8793, 8636)),
    ((12556, 15847), (12509, 12276), (19674, 11511), (12524, 11746)),
    ((36051, 12666), (13814, 12295), (14874, 20656), (14887, 15120)),
    ((16055, 20788), (15938, 15776), (14698, 15078), (14750, 14742)),
)


class Memory(C.Structure):
    _fields_ = [("version", C.c_uint)] + [
        (field, C.c_uint64) for field in ("total", "reserved", "free", "used")
    ]


class Memory7(unittest.TestCase):
    def test_orders_and_summary(self):
        for gpu in range(4):
            self.assertEqual(sum((n + gpu) % 2 for n in range(len(PAIRS))), 3)
        samples = [pair for row in PAIRS for pair in row]
        self.assertEqual(len(samples), 24)
        old, new = zip(*samples)
        self.assertEqual((statistics.median(old), statistics.median(new)),
                         (12_516.5, 11_893.5))
        self.assertEqual(sum(b < a for a, b in samples), 15)
        self.assertEqual((max(old), max(new)), (36_051, 20_788))

    def test_order_effect(self):
        # Even round + device sums put the original API first.
        wins = [0, 0]
        second_faster = 0
        for n, row in enumerate(PAIRS):
            for gpu, (old, new) in enumerate(row):
                first = (n + gpu) % 2
                wins[first] += new < old
                second_faster += (old < new) if first else (new < old)
        self.assertEqual(wins, [11, 4])
        self.assertEqual(second_faster, 19)
        self.assertEqual(sum(row[0][1] < row[0][0] for row in PAIRS), 3)

    def test_reserved_is_not_free(self):
        total, allocated, reserved, free = 102641958912, 96056901632, 668467200, 5916590080
        self.assertEqual(total, allocated + reserved + free)
        self.assertEqual(total - (allocated + reserved), free)
        self.assertLess(free, total - allocated)
        self.assertEqual((C.sizeof(Memory), Memory.free.offset), (40, 24))
        words = (0x02000028, total, reserved, free, allocated)
        raw = b"".join(word.to_bytes(8, "little") for word in words)
        reading = Memory.from_buffer_copy(raw)
        self.assertEqual(reading.version, (2 << 24) | C.sizeof(Memory))
        self.assertEqual(reading.free >> 20, 5642)
        self.assertEqual(reading.total, reading.used + reading.reserved + reading.free)


if __name__ == "__main__":
    unittest.main()
