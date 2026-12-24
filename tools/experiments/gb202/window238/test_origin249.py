# SPDX-License-Identifier: MIT
"""Only parse local data and literals. No session or operator code runs."""
import ast
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools.experiments.gb202.window238 import gateway, origin249


def spec(body):
    return [len(body), sha256(body).hexdigest()]


def example():
    body = b'{"stream":true,"stream_options":{"include_usage":true,"continuous_usage_stats":true}}'
    return dict(wire=spec(body), template=spec(body[:-1] + b',"request_id":"' + b"0"*32 + b'"}'))


def inputs():
    service = dict(ActiveState="active", SubState="running", MainPID="10")
    services = {"inference-auth-proxy": dict(service, MainPID="20"),
                "srbminer-workload": dict(service, MainPID="30"), "engine": service}
    cfg = dict(APPGEN="a"*32, PROXY=20, app_hash=gateway.RESULT_SHA256, boot="guest", file=[1, 2],
               group_end=[3, 4], instance="server", profile="profiles", services=services)
    committed = dict(pid=20, generation=cfg["APPGEN"], revision=1, at=10,
                     unknown=0, refused=1, admitted=0, started=True)
    identity = dict(stock=31, birth=300, miner=7, runtime=1)

    def row(at, count):
        return dict(pid=20, generation=cfg["APPGEN"], revision=2, interval=None,
                    at=at, admitted=count, completed=count, refused=1, unknown=0,
                    active=0, pending=0)

    guard = dict(safe=True)
    common = dict(identity, cfg=cfg, gateway_birth=101, status=[1, 7, False, 0, 0])
    state = dict(common, protection=guard, floor=dict(row(50, 5), open=True),
                 watch=dict(identity=[3, 4], populated=1, freeze=0, final=0),
                 last_seen=70.5, operation="closed", grant=False, spent=True)
    bound = dict(common, guard=guard, stable=True, floor=dict(row(40, 4), open=True),
                 C=dict(verified=True, health=[200, 200, 401]))
    closed = dict(operation="closed", leg="G", committed=True, service_verified=True,
                  slot_released=True, spent=True, grant=False, installed=gateway.RESULT_SHA256)
    audit = dict(boot="guest", committed=True, clean=True, protection=True, health=[200, 200, 401],
                 returned=dict(digest=gateway.RESULT_SHA256), rows=dict(committed=committed),
                 resources=dict(identity, **row(30, 2), frozen=0))
    prior = dict(cfg, PROXY=2, APPGEN="b"*32, app_hash=gateway.BASE_SHA256, runtime=1, miner=5,
                 listener="c"*64, nft_version="v", protection=guard, wire=spec(b'{}'),
                 template=spec(b'{"request_id":""}'), floor=dict(unknown=31), worker_generation="old")
    prior["services"] = dict(services, **{"inference-auth-proxy": dict(service, MainPID="2")})
    return [deepcopy(v) for v in (state, dict(data=bound), closed, dict(data=audit), prior)]


class Origin(unittest.TestCase):
    def test_only_new_floor_and_current_stock(self):
        args = inputs()
        options = example()
        cfg = origin249.build(*args, **options)
        self.assertEqual(cfg["last_seen"], args[0]["floor"])
        self.assertEqual(cfg["reconciled"], (20, "a"*32, 50, 0))
        self.assertEqual(cfg["stock"], 31)
        self.assertNotIn("worker_generation", cfg)
        cfg["floor"]["at"] = 0
        cfg["services"].clear()
        cfg["wire"].clear()
        self.assertEqual(cfg["last_seen"]["at"], 50)
        self.assertEqual(args, inputs())
        self.assertEqual(options, example())

    def test_reject_mixed_or_unrecovered_sources(self):
        for index, path, value in (
            (0, "floor.at", 39), (0, "floor.open", False), (0, "floor.pending", 1),
            (0, "floor.unknown", 31), (0, "floor.completed", 4), (0, "floor.pid", 2),
            (0, "floor.revision", 1), (0, "floor.generation", "b"*32),
            (0, "stock", 30), (0, "birth", 20), (0, "gateway_birth", 1),
            (0, "watch.freeze", 1), (0, "watch.identity", [1, 1]), (0, "cfg.extra", 1),
            (1, "data.floor.admitted", 10), (1, "data.C.verified", False),
            (2, "committed", False), (2, "spent", False), (2, "grant", True),
            (2, "operation", "other"), (2, "installed", gateway.BASE_SHA256),
            (3, "data.clean", False), (3, "data.health", [200, 200, 200]),
            (3, "data.rows.committed.pid", 2), (3, "data.resources.miner", 5),
            (4, "boot", "other"), (4, "services.engine.MainPID", "11"),
            (4, "listener", "missing"), (4, "nft_version", None),
        ):
            with self.subTest(path=path):
                args = inputs()
                obj = args[index]
                *keys, field = path.split(".")
                for key in keys:
                    obj = obj[key]
                obj[field] = value
                with self.assertRaises(ValueError):
                    origin249.build(*args, **example())

    def test_reject_stale_or_invalid_wire(self):
        args = inputs()
        for key, value in (("wire", [True, "b"*64]), ("wire", None), ("template", [15, "bad"]),
                           ("template", [110, "c"*64]), ("wire", args[-1]["wire"])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                origin249.build(*args, **(example() | {key: value}))
        for key in ("wire", "template"):
            args = inputs()
            args[-1][key] = example()[key]
            with self.subTest(stale=key), self.assertRaises(ValueError):
                origin249.build(*args, **example())

    @unittest.skipUnless(os.environ.get("CLEAR247_SCALE"), "provide CLEAR247_SCALE")
    def test_actual_snapshot_with_synthetic_client_pins(self):
        root = Path(os.environ["CLEAR247_SCALE"])
        args = [json.loads((root / name).read_bytes()) for name in
                ("clear247/state.json", "clear247/bindings.json", "g03/closed.json",
                 "g03/issue/clean.json")]
        source = ast.parse((root / "b48/release/job.py").read_bytes())
        literal, = (n.value for n in source.body if isinstance(n, ast.Assign)
                    and getattr(n.targets[0], "id", None) == "expected")
        prior = ast.literal_eval(literal)
        cfg = origin249.build(*args, prior, **example())
        self.assertEqual(cfg.keys(), prior.keys() - {"physical_uuids", "uuid", "worker_generation"})
        self.assertTrue(cfg["last_seen"] == args[0]["floor"] == cfg["floor"])
        self.assertTrue(all(cfg[k] == v for k, v in args[0]["cfg"].items()))
        self.assertTrue(cfg["reconciled"] == (cfg["PROXY"], cfg["APPGEN"], cfg["floor"]["at"], 0))


if __name__ == "__main__":
    unittest.main()
