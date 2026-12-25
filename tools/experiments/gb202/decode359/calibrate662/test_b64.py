"""Exercise the stock integration without importing a site job or connecting."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import stock
from .b64 import calibrate
from .test_stock import Owner


class StockBridge(unittest.TestCase):
    def setUp(self):
        self.kit = SimpleNamespace(devices=tuple("abcd"), inference=(11,12,13,14),
                                   native_sha="0"*64, check=lambda: True)
        self.w = w = Owner(self.kit)
        self.b = b = w.binding
        self.status = SimpleNamespace(read3=lambda pid, gen: w.read())
        self.verified = False
        self.birth = {p: p*2 for p in (11,12,13,14,19,21)}
        e = dict(physical_uuids=b.devices, PROXY=19, APPGEN="e"*32,
                 floor=dict(w.row, at=b.history[0], open=True),
                 reconciled=(*b.gateway[:2], *b.history), protection="stock", gateway_birth=38)
        self.site = SimpleNamespace(expected=e, RANKS19=b.inference, BIRTHS19=(22,24,26,28),
                  birth19=self.birth.get, metrics26=lambda: w.metrics(b),
                  ac=SimpleNamespace(status=lambda: w.held),
                  safe_status=lambda state, held, quiet: state is held and quiet,
                  clear26=self.clear, demand=lambda covered: 0 if covered else 1,
                  guard_data=lambda: "stock", clean=lambda: not w.closed and not w.held,
                  have=lambda key: key in ("restored", "marker-installed"), readrec=self.record)
        w.retired = lambda bound: bound == b and w.returns == 1

    def clear(self, demand, *, covered):
        self.assertEqual(demand, 0)
        self.assertTrue(covered)
        self.assertFalse(self.w.held)
        self.verified = True

    def record(self, key):
        self.assertEqual(key, "restored")
        r = self.w.restored(self.b)
        return dict(stock=21, birth=42, stock_contexts=4, stock_mode="idle", before=r.before,
                    gate=self.w.read()[0], http=r.http)

    def invoke(self):
        return calibrate(self.w, self.site, self.status, self.kit, self.b)

    def test_return(self):
        with patch.object(stock, "pulse", return_value="tested"):
            self.assertEqual(self.invoke(), "tested")
        self.assertTrue(self.verified)
        self.assertEqual(self.w.returns, 1)

    def test_invalid_prior_reconciliation(self):
        self.site.expected["reconciled"] = None
        with self.assertRaisesRegex(RuntimeError, "prior outcome"):
            self.invoke()
        self.assertFalse(self.w.events)

    def test_foreign_rank(self):
        self.birth[11] += 1
        with self.assertRaisesRegex(RuntimeError, "identity"):
            self.invoke()
        self.assertFalse(self.w.events)

    def test_no_return_for_missing_verification(self):
        self.site.have = lambda key: False
        with patch.object(stock, "pulse"), self.assertRaisesRegex(RuntimeError, "retirement"):
            self.invoke()
        self.assertEqual(self.w.returns, 1)

    def test_changed_protection(self):
        self.site.guard_data = lambda: "changed"
        with patch.object(stock, "pulse"), self.assertRaisesRegex(RuntimeError, "stock layout"):
            self.invoke()
        self.assertEqual(self.w.returns, 1)
