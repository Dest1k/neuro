"""Reproduce the failed-bind case offline with a pinned proxy and coordinator."""

import asyncio
import errno
import hashlib
import importlib
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PINS = {
    "__init__": "778d8d5eb60d8609f198c20a7fe8db3bf586dcd41c6d16ebcd3d0b064cb1b443",
    "cli": "e81ddc7cfa30bfd10f619831f72a58f671552ed9cbd816eb129b532bbf150737",
    "inference_profiles": "6be2a29263bfac08aeb7d459225574326939511cfcbee510ff2c17c6d0e94fe2",
    "inference_proxy": "4e06f2be10ae38f13ce773135064bc65ea1bf4df59925c4ccecc063167eb8f2d",
    "coordinator": "7faead6e0beddb5dd69a30c0f75d1c119edeac4b7f02bf16dd4f66261cd895b6",
    "power": "b1ca94b9bd022bf9c74e140b5a4ed071dfe77b2802441e2b41040e00bf37cad4",
}


def offline(event, args):
    if event in {"socket.connect", "socket.bind", "subprocess.Popen", "os.system"}:
        raise RuntimeError("offline")


def counts(coordinator):
    state = coordinator.status()
    return tuple(len(state[k]) for k in ("active", "queued", "unknown"))


async def check(case, duplicate):
    co = importlib.import_module("server_control.coordinator")
    proxy = importlib.import_module("server_control.inference_proxy")
    case.mkdir()
    power = case / "power.json"
    power.write_text('{"power_commissioned":true}')
    engine, miner = co.SimEngine(), co.SimMiner()
    engine.running = engine.ready = True
    engine.idle = False
    control = co.Coordinator(case / "state.json", co.PowerView(power), miner, engine)
    control.journal_path = case / "events.log"
    control.mark_engine("ready")
    control.reconcile()
    assert control.authorize_forward("running")["forward"]
    assert control.reserve("waiting")["forward"]
    assert counts(control) == (1, 1, 0)
    events = []

    def call(method, path, body, timeout):
        assert (method, path) == ("POST", "/recover")
        events.append("recover")
        return control.recover()

    async def busy(*args, **kwargs):
        events.append("bind")
        raise OSError(errno.EADDRINUSE, "simulated busy listener")

    if duplicate:
        with (
            patch.object(proxy, "ProfileStore", return_value=object()),
            patch.object(proxy, "ensure_pepper", return_value=bytes(32)),
            patch.object(proxy, "call", call),
            patch.object(asyncio, "start_server", busy),
        ):
            try:
                await proxy.main()
            except OSError as err:
                assert err.errno == errno.EADDRINUSE
            else:
                raise AssertionError("expected bind failure")
        assert events == ["recover", "bind"]
    after = counts(control)
    admit = control.authorize_forward("waiting")
    release = control.release("running")
    if duplicate:
        assert after == (0, 0, 2)
        assert not admit["forward"] and admit["http"] == 409
        assert release == {"ok": False, "error": "unknown_requires_confirm"}
    else:
        assert after == (1, 1, 0)
        assert admit["forward"] and admit["http"] == 200 and release["ok"]
    print(
        case.name,
        events,
        "active/queued/unknown",
        after,
        "admit",
        admit["http"],
        "release",
        release.get("error", "ok"),
    )


def run(source, root):
    package = root / "server_control"
    package.mkdir()
    for name, digest in PINS.items():
        data = (source / (name + ".py")).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"unverified source: {name}")
        (package / (name + ".py")).write_bytes(data)
    sys.path.insert(0, str(root))
    co = importlib.import_module("server_control.coordinator")
    is_file = Path.is_file

    def enabled(path):
        return path.name == "srbmod-gpu.active" or is_file(path)

    with (
        patch.object(co, "GATE_LOG", root / "gate.log"),
        patch.object(Path, "is_file", enabled),
    ):
        for duplicate in (False, True):
            name = "busy" if duplicate else "control"
            asyncio.run(asyncio.wait_for(check(root / name, duplicate), 5))


if __name__ == "__main__":
    if not (
        __debug__
        and sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
    ):
        raise SystemExit("use python3 -IBS tools/clock_access42.py <pinned sources>")
    sys.addaudithook(offline)
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(sys.argv[1]), Path(tmp))
