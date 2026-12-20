# SPDX-License-Identifier: MIT
"""Проверить одну правку HOST103 и свойство окна без запуска движка."""
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE / "candidate.patch"
ATTEMPTS = 64
FUTURE = 7
OLD_CALL = ("                const auto plan = ledger.claim(*ticket.job, "
            "options.reserve_group, bool(options.scan_batch));")
NEW_CALL = ("                const auto plan = ledger.claim(*ticket.job, "
            "options.reserve_group, false);")


def hunk_lines(text):
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("@@"))
    return [line for line in lines[start + 1:] if line.startswith((" ", "+", "-"))]


class WindowModel:
    """Упрощённая модель для серий без находок, без гонок и сбоев диска."""

    def __init__(self):
        self.next_id = 10
        self.window = {}

    def claim(self, precover_window):
        grouped = bool(precover_window)
        if not grouped:
            self.window = {}
        series = self.next_id
        self.next_id += 1
        if grouped:
            if self.window.get("remaining"):
                self.window["remaining"] -= 1
                self.window["next_id"] = self.next_id
            else:
                self.window = {"next_id": self.next_id, "remaining": FUTURE}
        return series

    def extend_window(self):
        window = self.window
        if (window.get("remaining") or not window.get("next_id") or
                window["next_id"] != self.next_id):
            return False
        self.window = {"next_id": self.next_id, "remaining": FUTURE}
        return True


class TestHost103(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The README extracts both full files from the same Git revision.
        cls.source = (HERE / "native/host/miner_ledger.cpp").read_text(encoding="utf-8")
        cls.patch = PATCH.read_text(encoding="utf-8")
        cls.code = (HERE / "native/host/miner_engine.cpp").read_text(encoding="utf-8").splitlines()

    def test_patch_is_one_call_site(self):
        self.assertIn(OLD_CALL, self.code)
        self.assertEqual(self.patch.count("diff --git "), 1)
        self.assertIn("--- a/native/host/miner_engine.cpp", self.patch)
        self.assertIn("+++ b/native/host/miner_engine.cpp", self.patch)
        hunk = hunk_lines(self.patch)
        removed = [line[1:] for line in hunk if line.startswith("-")]
        added = [line[1:] for line in hunk if line.startswith("+")]
        self.assertEqual(removed, [OLD_CALL])
        self.assertEqual(added, [NEW_CALL])

    def test_hunk_context_is_in_source(self):
        hunk = hunk_lines(self.patch)
        old = [line[1:] for line in hunk if line.startswith((" ", "-"))]
        for start in range(len(self.code) - len(old) + 1):
            if self.code[start:start + len(old)] == old:
                break
        else:
            self.fail("контекст candidate.patch не найден в source.txt")

    def test_only_batch_changes_argument(self):
        def original(scan_batch):
            return bool(scan_batch)

        def patched(scan_batch):
            return False

        self.assertFalse(original(False))
        self.assertFalse(patched(False))  # управляемый путь не изменился
        self.assertTrue(original(True))
        self.assertFalse(patched(True))  # batch теряет только precover_window

    def test_extend_window_is_inert_without_a_window(self):
        self.assertIn("!w.next_id", self.source)
        model = WindowModel()
        model.claim(True)
        self.assertTrue(model.window)
        model.claim(False)  # claim сбрасывает прежнее окно
        self.assertEqual(model.window, {})
        self.assertFalse(model.extend_window())
        model.claim(False)
        self.assertEqual(model.window, {})
        self.assertFalse(model.extend_window())

    def test_extend_window_alone_does_not_disable_coverage(self):
        # Контрпример: вызов extend_window удалён, но claim ещё передаёт true.
        model = WindowModel()
        model.claim(True)
        self.assertEqual(model.window["remaining"], FUTURE)
        for _ in range(FUTURE):
            model.claim(True)
        self.assertEqual(model.window["remaining"], 0)
        model.claim(True)  # claim снова публикует окно без extend_window
        self.assertEqual(model.window["remaining"], FUTURE)

    def test_reservation_and_recovery_volume(self):
        # Оба снимка резервируют текущую серию целиком. Меняется только запас
        # будущих серий: 64 против 64 + 7 * 64 = 512 при восстановлении.
        self.assertEqual(ATTEMPTS * (1 + FUTURE), 512)
        self.assertIn("{7, limit", self.source)
        self.assertEqual(ATTEMPTS, 64)
        original = {"current": ATTEMPTS, "future": FUTURE}
        patched = {"current": ATTEMPTS, "future": 0}
        self.assertEqual(original["current"], patched["current"])
        self.assertEqual(ATTEMPTS * (1 + patched["future"]), 64)
        self.assertEqual(ATTEMPTS * (1 + original["future"]), 512)


if __name__ == "__main__":
    unittest.main()
