# SPDX-License-Identifier: MIT
"""Local return-path checks. Supply an isolated build fixture, never a live host."""
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import tempfile
import time
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch


FIXTURE = os.environ.get('NEURO_RETURN520_FIXTURE')


@unittest.skipUnless(FIXTURE, "requires the isolated return candidate")
class Idle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global route, iso, rt, pin
        td = tempfile.TemporaryDirectory()
        cls.addClassCleanup(td.cleanup)
        _, modules = runpy.run_path(FIXTURE)['load'](Path(td.name))
        route = modules['paired_route']
        iso = modules['isolated415']
        rt = modules['route422']
        pin = modules['pin_guard']

    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.now=0
        self.site=N(inventory=((11,"192.0.2.3","192.0.2.2"),(),{}),temp={"pid":12},
                    protected=Mock(return_value=True),_time=Mock())
        self.engine=stack.enter_context(patch.object(iso,'engine_idle'))
        self.sent=stack.enter_context(patch.object(route,'_delivered'))
        stack.enter_context(patch.object(route.g,'clock',lambda:self.now))
        self.sleep=stack.enter_context(patch.object(time,'sleep',side_effect=self.advance))
        self.real=iso.transport
        self.transport=stack.enter_context(patch.object(iso,'transport'))

    def advance(self,seconds):
        self.assertEqual(seconds,.025)
        self.now+=round(seconds*10**9)

    def test_transient(self):
        for fault in (iso.DirectImbalance,iso.BridgeImbalance,iso.BothImbalances):
            with self.subTest(fault=fault.__name__):
                self.engine.reset_mock();self.sent.reset_mock();self.sleep.reset_mock()
                self.transport.side_effect=[fault("unaccounted private path"),None]
                self.assertTrue(route.Route.idle(self.site))
                self.engine.assert_called_once();self.sent.assert_called_once()
                self.sleep.assert_called_once_with(.025)

    def test_persistent(self):
        self.transport.side_effect=iso.BridgeImbalance("unaccounted private path")
        with self.assertRaises(iso.BridgeImbalance):
            route.Route.idle(self.site)
        self.assertEqual(self.transport.call_count,4)
        self.engine.assert_called_once();self.sent.assert_not_called()
        self.assertEqual(self.now,75*10**6)

    def test_other_errors_never_retried(self):
        for reason in ('engine listener count','foreign public owner','direct engine access',
                       'unaccounted private path','direct sender','uncovered service path'):
            with self.subTest(reason=reason):
                self.transport.reset_mock()
                self.transport.side_effect=ValueError(reason)
                with self.assertRaises(ValueError):
                    route.Route.idle(self.site)
                self.transport.assert_called_once()
                self.sleep.assert_not_called()
                self.sent.assert_not_called()

    def test_clock_expires(self):
        def slow(*args):
            self.now+=240*10**6
            raise iso.DirectImbalance("unaccounted private path")
        self.transport.side_effect=slow
        with self.assertRaises(iso.DirectImbalance):
            route.Route.idle(self.site)
        self.transport.assert_called_once();self.sleep.assert_not_called()

    def test_expired_phase_during_wait(self):
        self.site._time.side_effect=[True,pin.Refused('expired')]
        self.transport.side_effect=iso.DirectImbalance('unaccounted private path')
        with self.assertRaises(pin.Refused):route.Route.idle(self.site)
        self.transport.assert_called_once();self.sent.assert_not_called()

    def test_public_delivery_failure(self):
        self.sent.side_effect=pin.Refused('client delivery pending')
        with self.assertRaises(pin.Refused):route.Route.idle(self.site)
        self.engine.assert_called_once();self.transport.assert_called_once()
        self.sent.assert_called_once();self.sleep.assert_not_called()

    def test_busy_or_unprotected(self):
        self.engine.side_effect=ValueError('engine busy')
        with self.assertRaises(ValueError):route.Route.idle(self.site)
        self.site.protected.side_effect=pin.Refused('unprotected')
        with self.assertRaises(pin.Refused):route.Route.idle(self.site)
        self.engine.assert_called_once();self.transport.assert_not_called()

    def test_distinguish_listener_and_balances(self):
        front=route.FRONT[0]
        vip,lo=[iso.addr(ip)+":7530" for ip in (front,iso.LOCAL)]
        base=[(vip,"","0A",1),(lo,"","0A",2)]
        engine,readers,_=self.site.inventory
        target=iso.addr(engine[1])+":7530"
        listener=(target,'','0A',4)
        direct=(lo,'','01',2)
        bridge=(iso.addr(iso.LOCAL)+':ABCD',target,'01',2)
        def run(host,guest):
            with patch.object(iso,'sockets',side_effect=[{1},{2}]),patch.object(iso,'rows',side_effect=[host,guest]):
                self.real(front,12,engine,readers)
        run(base,[listener])
        for rows,reason in (([direct],iso.DirectImbalance),([bridge],iso.BridgeImbalance),([direct,bridge],iso.BothImbalances)):
            with self.assertRaises(reason):run(base+rows,[listener])
        for guest in ([],[listener,listener]):
            with self.assertRaisesRegex(ValueError,'engine listener count'):run(base,guest)

if __name__=="__main__":unittest.main()
