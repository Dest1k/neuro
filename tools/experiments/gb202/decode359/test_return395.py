# SPDX-License-Identifier: MIT
"""Replay the running trial in a temporary directory with simulated I/O.

Use NEURO_SCALE26 pointing to the closed archive and python3 -IBS test_return395.py.
The service manager, power checks, GPU release, HTTP and Docker are test doubles.
"""
from dataclasses import asdict, replace
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


INV = "56" * 16


def verify(path, expected):
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"unexpected archive file {path.name}")


def load_fixture(root, build):
    if not (__debug__ and sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise RuntimeError("run in a separate process with python3 -IBS")
    base = root / "adopt389"
    manifest = base / "SHA256SUMS"
    verify(manifest, "79f23b41fa47101e123893175d99e64d9d23ba427d9a45ba4199e1df5693b59e")
    for line in manifest.read_text().splitlines():
        digest, name = line.split("  ")
        verify(base / name, digest)
    verify(root / "return375/verify.py", "2d94ec5d9d1355e4d9aaa894f744d6cae27201365fb3c7a25d0d2faabf1e7844")
    spec = importlib.util.spec_from_file_location("fixture389", base / "test_adopt.py")
    fx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fx)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import return395
    fx.tree["adopt.py"] = return395.integrate(fx.tree["adopt.py"])
    fx.setup(build)
    return fx


def trial_engine(fx):
    class Trial(fx.Engine):
        restored = False
        fault = None

        def launch(self, ended):
            s = self.store
            self.candidate = fx.pg.Pin("d"*64, "sha256:" + "e"*64, "f"*64)
            with fx.a.barrier(s, handover=True), s.lock():
                pending = s.write(ended, fx.pg.Gate(self.candidate, "pending",
                                                   boot=self.boot(), until=self.now()+20))
                self.trial_scope = fx.a.instance(pending)
                self.trial_unit = fx.a.unit(self.trial_scope)
                key = fx.e.permit(s, pending, self.trial_scope)
                fx.e.once(s, "index-" + self.trial_scope, key)
            with s.lock("permit-" + INV):
                with s.lock():
                    s.write(pending, replace(pending, mode="once", owner=INV))
                self.worker = fx.alt.Supervisor(s, self, INV, self.trial_scope, ticket=key)
                self.worker.docker = self.Docker
                assert self.worker.activate() == self.candidate
            self.active = s.read()
            assert self.active.owner == INV and self.active.mode == "spent"
            assert fx.e.read(s, "claim-"+key) == fx.e.read(s, "effect-"+key) == INV

        def start(self, store, pin, check):
            if pin == self.candidate:
                check()
                return True
            assert self.restored
            return super().start(store, pin, check)

        def observe(self, fn, inv, *, unit, initial_state="active"):
            if inv != INV:
                return super().observe(fn, inv, unit=unit)
            assert unit == self.trial_unit
            self.mock = bus = fx.bus.Fake(fx.bus.stop, unit)
            bus.before["InvocationID"] = bytes.fromhex(inv)
            bus.acquire()
            return bus.module._observe(fn, inv, bus, lambda obj, kind: obj, bus,
                                       initial_state, unit=unit)

        def stop_model(self):
            if fx.a.target() == fx.bus.BASE:
                return super().stop_model()
            assert fx.a.target() == self.trial_unit and fx.a.recheck("stop-model")
            if self.fault != "missing-ended":
                self.worker.stop()
            return dict(stopped=True, model_hold=True)

        def stop(self, store, pin):
            if pin == self.pin:
                return super().stop(store, pin)
            assert pin == self.candidate and store.read().owner == INV

        def trial_pin(self, v, r):
            return replace(self.candidate, cid="9"*64) if self.fault == "wrong-pin" else self.candidate

        def trial_release(self, active, unit):
            assert active == self.active and unit == self.trial_unit
            result = self.release({"pin": asdict(self.candidate)})
            return dict(result, unit_name=unit, gpu_released=self.fault != "gpu")

        def restore_roles(self, original_pin, trial_pin):
            assert (original_pin, trial_pin) == (self.pin, self.candidate)
            assert not self.restored
            if self.fault == "roles":
                return False
            self.restored = True
            return True

    return Trial


@unittest.skipUnless(os.getenv("NEURO_SCALE26"), "supply closed SCALE26 archive")
class Return395(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.fx = load_fixture(Path(os.environ["NEURO_SCALE26"]).resolve(), cls.root / "pkg")
        cls.engine = trial_engine(cls.fx)

    def stopped_c(self, engine):
        fx = self.fx
        io = engine(self.root / self._testMethodName, 173)
        self.enterContext(patch.object(fx.adopt.start_job, "observed_start", io.observe))
        self.enterContext(patch.object(fx.adopt.stop_job, "observed_stop", io.observe))
        fx.bind_fake(io)
        self.legacy = fx.stopped(io)
        return io

    def launched(self):
        io = self.stopped_c(self.engine)
        io.launch(self.legacy)
        return io

    def test_return(self):
        fx, io = self.fx, self.launched()
        s = io.store
        self.assertEqual(fx.adopt.recover(s, io), "returned")
        self.assertEqual([(url, json.loads(body)["target"]) for url, body in io.posts],
                         [("/stop-model", fx.a.SERVICE), ("/stop-model", io.trial_scope),
                          ("/start-model", io.scope)])
        self.assertTrue(io.scope.startswith("r-") and io.restored)
        self.assertEqual(s.read().pin, io.pin)
        self.assertGreater(s.read().seq, io.active.seq)
        self.assertEqual((s.read().mode, s.read().owner), ("spent", fx.bus.NEW))
        self.assertEqual(fx.e.read(s, "legacy-release")["ended"], asdict(self.legacy))
        self.assertEqual(fx.e.read(s, "trial-release")["ended"],
                         asdict(io.active.stopped(io.boot())))
        self.assertEqual(fx.e.read(s, "fence")["stage"], "recover")
        fx.deny("duplicate recovery", lambda: fx.adopt.recover(s, io))
        self.assertEqual(len(io.posts), 3)

    def reject(self, fault, stops, reason, error=None):
        fx, io = self.fx, self.launched()
        io.fault = fault
        io.fail = fault == "lost"
        with self.assertRaisesRegex(error or fx.pg.Refused, reason):
            fx.adopt.recover(io.store, io)
        fx.deny("no second attempt", lambda: fx.adopt.recover(io.store, io))
        self.assertEqual([url for url, body in io.posts], ["/stop-model"] * stops)
        self.assertFalse(io.restored)
        self.assertFalse((io.store.path / "return-dispatch").exists())
        return io

    def test_missing_ended(self):
        self.reject("missing-ended", 2, "trial ended mismatch")

    def test_wrong_pin(self):
        self.reject("wrong-pin", 1, "not the activated trial")

    def test_gpu_retained(self):
        self.reject("gpu", 2, "trial release unverified")

    def test_role_restore_failed(self):
        self.reject("roles", 2, "roles not restored")

    def test_lost_stop_reply(self):
        io = self.reject("lost", 2, "lost reply", RuntimeError)
        self.assertEqual(io.store.read(), io.active.stopped(io.boot()))
        self.assertFalse((io.store.path / "trial-stop-job").exists())

    def test_legacy_only(self):
        fx = self.fx
        io = self.stopped_c(fx.Engine)
        self.assertEqual(fx.adopt.recover(io.store, io), "returned")
        self.assertEqual([url for url, body in io.posts], ["/stop-model", "/start-model"])
        self.assertFalse((io.store.path / "trial-release").exists())


if __name__ == "__main__":
    unittest.main()
