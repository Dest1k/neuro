"""Offline PAIR8J or PAIR9 drafts 2 and 4. Read the guest as data, never import it."""
import ast
import hashlib
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace as Stub
import unittest

fixture, guest = map(Path, sys.argv[1:])
assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
assert hashlib.sha256(fixture.read_bytes()).hexdigest() == "019b4abcfcbb4d2000616c2fcbaee2015fa64163ec19588f6da5747996111312"
base = runpy.run_path(str(fixture))
revision = {
    "1efc37930011fedf6ec1d84b69cefc253389cdfc2119f87453fcfd6172cae95a": "PAIR8J",
    "f477aee4329742f62ab1f6217b8bfc5e74286e7baadf6ccba73760b3271b2533": "PAIR9",
    "a0a2fcf860b6a3139fd15f4ebbde362bb80c5d0806b0d4edb4903d2dcc670a2a": "PAIR9",
}[hashlib.sha256(guest.read_bytes()).hexdigest()]
print(revision, flush=True)
# Keep the actual service and GPU checks before and after the synthetic POST.
base["PINS"].update(
    pin="d81587c4f506195faeb9ab9d3d2aaa46dd603031aa28d435a331a43c6df00386",
    full="4935d750d6f13cf9abbb02084d54c0f56d9d4a9f1e85b6a26e5f4a0e1c3df99f",
    resident="f10fc1ad5bbaf7a5b132de220893d1cbd913cd03b1eb44a4d7033fe65b8fffba",
    resumed="d78f9024c001d07cf8e8931cb0bc9256093a19cb3adf4234990ed818eac8418d")
if revision == "PAIR9":
    base["PINS"].update(
        pin="aeae74cbfea8e1c4b84e8d9603a0f17a8fee35200c965f3f7637e53d5db0a41e",
        release_pins9="479a511bf67ac3aecafefb9c7c7e84371c8cc545b49042fd40317bb0cc4a85f1",
        release_gate="c8eaf527581c046c7000e3c257dfc62f4484b3e7180db19a67aa89d4ea76f7a1",
        restore="11e0b2fb4c3abce3e582708fd67050f41dd3cdce1d666a1473a061fda4b793e4")


class Rehearsal(base["Restore"]):
    code = base["extract"](guest)
    # Use the literal required by the pinned roster comparison, without publishing paths.
    miner, = [node.value for fn in ast.parse(guest.read_bytes()).body
              if getattr(fn, "name", "") == "resumed" for node in ast.walk(fn)
              if isinstance(node, ast.Constant) and isinstance(node.value, str)
              and node.value.endswith("/SRBMiner-MULTI")]

    def setUp(self):
        super().setUp()
        self.gateway = "a"
        self.model = "m"
        self.residual = False
        self.returned_cards = 4
        self.spotted = False
        s = self.scope
        s["__builtins__"].update(range=range, len=len, set=set)
        fields = dict(ActiveState="active", Job="")
        expected = {"inference-auth-proxy": dict(fields, InvocationID="a"),
                    "server-model": dict(fields, InvocationID="m")}
        s["CONFIG"]["services"] = expected
        def show(cmd, verb, unit, *_):
            self.assertEqual((cmd, verb), ("systemctl", "show"))
            values = expected[unit].copy()
            if unit == "inference-auth-proxy":
                values["InvocationID"] = self.gateway
            if unit == "server-model":
                values["InvocationID"] = self.model
            return "\n".join(f"{k}={v}" for k, v in values.items())
        def devices():
            result = [(i+1, "VLLM::Worker_TP"+str(i)) for i in range(4)]
            if self.posts or not self.held["benchmark_hold"]:
                result += [(self.new_pid, self.miner)]*self.returned_cards
            elif self.residual or self.blocked == "device":
                result.append((55, "worker"))
            return result
        s["ac"].run, s["ac"].verify, s["ac"].p = show, lambda _: b"ok", None
        s["os"].path = Stub(lexists=lambda _: False)
        s["b"].sysdata = lambda: dict(oom=0)
        def inspection():
            self.inspections += 1
        s.update(POST=True, sources=inspection,
                 h=Stub(home=Path("home"),trial=Stub(exists=lambda:False)), w=Path("w"),
                 ev=Stub(store=Stub(ensure_clean=lambda:None, read=lambda:("m",57)),
                         current=lambda:None, state=lambda:None,
                         configuration=lambda:None, logcheck=lambda:None,
                         identities=lambda stock:dict(miner=self.new_pid,
                             workers=[(i+1, 0, i) for i in range(4)]),
                         pg=Stub(Gate=lambda q,mode,owner,seq:(owner,seq)),q=None),
                 P=lambda *_:Stub(is_file=lambda:True,exists=lambda:self.old_pid_alive),
                 RANKS=[1,2,3,4], devices=devices,
                 sp=Stub(DEVNULL=None,run=lambda *a,**kw:Stub(returncode=int(not self.spotted))))

    def post(self, method, path, *args, **kwargs):
        self.assertEqual(path, "/unhold-miner")
        return super().post(method, path, *args, **kwargs)

    def test_prebound_new_gateway(self):
        self.gateway = "b"
        self.scope["CONFIG"]["services"]["inference-auth-proxy"]["InvocationID"] = "b"
        self.restore()
        self.assertEqual(self.posts, [("POST",True,True)])
        self.assertEqual(self.notes["restored"]["gen"], 3)

    def changed_gateway(self, between):
        with self.assertRaisesRegex(RuntimeError, "service identity"):
            self.restore()
        self.assertNotIn("restored", self.notes)
        if revision == "PAIR8J":
            self.assertEqual(list(self.notes), ["post","release"] if between else ["post"])
            self.assertEqual(self.posts, [])
            self.assertGreaterEqual(self.elapsed, 35)
        else:
            self.assertEqual(list(self.notes), ["post","release","reply"])
            self.assertEqual(self.posts, [("POST",True,True)])
            self.assertTrue(self.notes["reply"]["confirmed"])
            self.assertFalse(self.status()["benchmark_hold"])
            self.assertEqual(self.inspections, 1)

    def test_gateway_changed_before_release(self):
        self.gateway = "b"
        self.changed_gateway(False)

    def test_gateway_changed_between_checks(self):
        self.on_release = lambda: setattr(self, "gateway", "b")
        self.changed_gateway(True)

    def test_model_changed_between_checks(self):
        self.on_release = lambda: setattr(self, "model", "other")
        with self.assertRaisesRegex(RuntimeError, "service identity"):
            self.restore()
        self.assertEqual(list(self.notes), ["post","release"])
        self.assertEqual(self.posts, [])

    if revision == "PAIR9":
        def test_no_exception_outside_return(self):
            self.scope["POST"] = False
            with self.assertRaisesRegex(RuntimeError, "release only"):
                self.restore()
            self.assertEqual(self.posts, [])

        def test_changed_gateway_foreign_hold(self):
            self.gateway = "b"
            self.record["inv"] = "foreign"
            with self.assertRaisesRegex(RuntimeError, "scope"):
                self.restore()
            self.assertEqual(self.posts, [])

        def test_changed_gateway_late_context(self):
            self.gateway = "b"
            self.on_release = lambda: setattr(self, "residual", True)
            with self.assertRaisesRegex(RuntimeError, "cuda ownership"):
                self.restore()
            self.assertEqual(self.posts, [])

    def test_late_context(self):
        self.on_release = lambda: setattr(self, "residual", True)
        with self.assertRaisesRegex(RuntimeError, "cuda ownership"):
            self.restore()
        self.assertEqual(self.posts, [])

    def test_worker_still_present(self):
        self.spotted = True
        with self.assertRaisesRegex(RuntimeError, "worker alive"):
            self.restore()
        self.assertEqual(self.posts, [])

    def test_late_clearance_and_cancel(self):
        self.exit.update(SERVICE_RESULT="signal", EXIT_STATUS="TERM")
        self.residual = True
        def wait(dt):
            self.sleep(dt)
            self.residual = self.elapsed < 2
        self.scope["time"].sleep = wait
        self.restore()
        self.assertTrue(self.elapsed >= 2 and self.elapsed < 3)
        self.assertEqual(self.notes["restored"]["gen"], 3)
        self.assertEqual(self.posts, [("POST",True,True)])

    def test_incomplete_stock_after_release(self):
        self.returned_cards = 3
        with self.assertRaisesRegex(RuntimeError, "return"):
            self.restore()
        self.assertEqual(self.posts, [("POST",True,True)])
        self.assertNotIn("restored", self.notes)

    def test_owner_generation_between_checks(self):
        self.on_release = lambda: self.held.update(runtime_generation=5)
        with self.assertRaisesRegex(RuntimeError, "hold ownership"):
            self.restore()
        self.assertEqual(self.posts, [])

if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
