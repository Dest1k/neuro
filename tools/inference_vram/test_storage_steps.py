import unittest

from storage_steps import MIB, OBSERVED, OUTPUT, WINDOWS, segment, simulate, storage, totals


class StorageSteps(unittest.TestCase):
    def test_padding_and_rounding(self):
        self.assertEqual(storage(4032, 32736), 504 * MIB)
        self.assertEqual(storage(2050, 32736), 256 * MIB + MIB // 2)
        self.assertEqual(segment(storage(2050, 32736)), 258 * MIB)
        self.assertEqual(storage(1982, 32736), 248 * MIB)
        self.assertEqual(storage(3855, 34816), 512 * MIB + MIB // 8)
        self.assertEqual(segment(512 * MIB + 1), 514 * MIB)

    def test_separate_observations(self):
        waves = simulate()
        self.assertEqual(totals(waves), (668, 3448, 1026, 514, 1032, 1036))
        self.assertEqual([o - m for o, m in zip(OBSERVED, totals(waves))],
                         [0, 0, 0, 6, 0, 0])
        self.assertEqual([[e.length for e in w] for w in waves[2:]],
                         [[65536, 69632], [135168], [385024] * 2, [815104] * 2])

    def test_alternatives(self):
        self.assertEqual(totals(simulate(retain=False)), (668, 3448, 1026, 0, 516, 518))
        self.assertEqual(totals(simulate(padded=False)), (668, 3448, 512, 514, 0, 0))
        self.assertNotEqual(totals(simulate(ratio=1)), totals(simulate()))
        self.assertEqual(totals(simulate(replay=True)), totals(simulate()))
        self.assertEqual(totals(simulate(256))[:2], (668, 514))
        self.assertEqual(totals(simulate(256, replay=True))[:2], (668, 514))
        self.assertNotEqual(totals(simulate(256, replay=True))[-1],
                            totals(simulate(256))[-1])

    def test_initial_blocks_and_order(self):
        base = totals(simulate())
        for init in [(), (128,), (160, 160), (191,), (192,)]:
            self.assertEqual(totals(simulate(initial=init))[1:], base[1:])
        self.assertEqual(totals(simulate(initial=()))[0], 1148)
        self.assertEqual(totals(simulate(windows=WINDOWS[1:]))[0], 3864)
        self.assertEqual(totals(simulate(windows=WINDOWS + WINDOWS[-1:])), base + (0,))
        self.assertEqual(totals(simulate(windows=(8192, 16384) + WINDOWS)), (0, 0) + base)

    def test_cap_256_storage_and_replay(self):
        waves = simulate(256)
        self.assertEqual([(e.length, e.segment_mib) for e in waves[1]],
                         [(32768, 256), (45056, 258)])
        self.assertEqual(sum(totals(waves)), 2486)
        self.assertEqual([(e.ratio, e.segment_mib) for e in waves[-1]],
                         [(2, 262), (2, 262)])
        replay = simulate(256, replay=True)
        self.assertEqual(sum(totals(replay)), 3022)
        self.assertEqual([(e.ratio, e.segment_mib) for e in replay[-1]],
                         [(1, 262), (1, 264), (1, 266), (1, 268)])

    def test_lifetime_discriminator(self):
        windows = (32768, 65536, 69632 + OUTPUT)
        for replay in (False, True):
            with self.subTest(replay=replay):
                retained = simulate(256, windows=windows, replay=replay)
                released = simulate(256, windows=windows, replay=replay, retain=False)
                self.assertEqual(retained[:2], released[:2])
                self.assertEqual(released[-1], ())
                event, = retained[-1]
                self.assertEqual((event.length, event.ratio, event.part, event.rows),
                                 (69632, 2, 1, 1927))
                self.assertEqual(event.storage_bytes, 256 * MIB + MIB // 16)
                self.assertEqual(event.segment_mib, 258)

    def test_one_pass_inputs(self):
        self.assertEqual(simulate(windows=iter(WINDOWS), initial=iter([160])), simulate())

    def test_bounds(self):
        for args in [dict(cap=0), dict(windows=(0,)), dict(ratio=1, replay=True),
                     dict(initial=(-1,)), dict(cap=2**20), dict(windows=(1048577,)),
                     dict(retain="False"), dict(padded=0), dict(replay=1)]:
            with self.assertRaises(ValueError):
                simulate(**args)
