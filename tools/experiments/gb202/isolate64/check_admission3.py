"""Run against the staged handler with the synthetic AF_UNIX fixtures."""

import asyncio
import hashlib
import json
import runpy
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


def snapshot(lab, *, uid=0):
    writer = Mock()
    writer.get_extra_info.return_value.getsockopt.return_value = struct.pack(
        "3i", 1, uid, uid
    )
    lab.gateway._status(None, writer)
    writer.close.assert_called_once()
    if uid:
        writer.write.assert_not_called()
        return
    row = json.loads(writer.write.call_args.args[0])
    assert row["admitted"] == row["active"] + row["completed"] + row["unknown"]
    assert row["interval"] == (list(f.LEASE) if lab.closed else None)
    return row


async def wait_slot(lab, path, cancel):
    entered, release = asyncio.Event(), asyncio.Event()
    real = lab.gateway.preprocess_slots.acquire

    async def hold():
        entered.set()
        await release.wait()
        return await real()

    with patch.object(lab.gateway.preprocess_slots, "acquire", hold):
        snapshot(lab, uid=1000)
        first = await lab.begin(b"".join(f.request(path)))
        await entered.wait()
        lab.closed = True
        initial = snapshot(lab)
        assert not lab.events and initial["active"] == initial["admitted"] == 1
        new = await lab.begin(b"".join(f.request(path)))
        f.maintenance(await new.recv())
        assert snapshot(lab)["refused"] == 1 and not lab.events
        if cancel:
            first.task.cancel()
            await asyncio.gather(first.task, return_exceptions=True)
            assert first.task.cancelled()
        else:
            release.set()
            data = await first.recv()
            if path == f.CHAT:
                f.delivered(data)
            else:
                assert data == f.SHORT
        row = snapshot(lab)
        assert row["active"] == row["pending"] == 0
        assert row["completed"] == int(not cancel) and row["unknown"] == int(cancel)
        assert row["revision"] == initial["revision"]
        lab.closed = False
        assert snapshot(lab)["revision"] == initial["revision"] + 1


async def cleanup(lab):
    entered, release = asyncio.Event(), asyncio.Event()
    real = lab.gateway._complete_request

    async def hold(*args):
        entered.set()
        await release.wait()
        return await real(*args)

    with patch.object(lab.gateway, "_complete_request", hold):
        first = await lab.begin(b"".join(f.request()))
        await first.pressure.wait()
        lab.closed = True
        assert snapshot(lab)["active"] == 1
        recv = asyncio.create_task(first.recv())
        await entered.wait()
        assert snapshot(lab)["active"] == 1
        release.set()
        f.delivered(await recv)
        assert snapshot(lab)["completed"] == 1 and lab.drained()


async def run():
    from functools import partial

    for route in (f.CHAT, "/tokenize"):
        for cancel in (False, True):
            await f.Lab(api).exercise(partial(wait_slot, path=route, cancel=cancel))
    await f.Lab(api).exercise(cleanup)
    for route in boundary.ROUTES:
        for order in ("before", "after"):
            await boundary.Delayed(api).exercise(
                partial(
                    boundary.race,
                    path=route,
                    interval=api._maintenance_interval,
                    order=order,
                )
            )
    for index, route in enumerate(boundary.ROUTES):
        await boundary.Delayed(api).exercise(
            partial(
                boundary.boundary,
                held_path=route,
                new_path=boundary.ROUTES[(index + 1) % 4],
                interval=api._maintenance_interval,
            )
        )
    for route in (f.CHAT, "/tokenize"):
        await f.Lab(api).exercise(
            partial(boundary.upload, path=route, interval=api._maintenance_interval)
        )
    print(
        "19 scenarios passed: slot, cancellation, cleanup, status, races, recovery, uploads"
    )


if __name__ == "__main__":
    assert (
        __debug__
        and sys.flags.isolated
        and sys.flags.dont_write_bytecode
        and sys.flags.no_site
    )
    boundary = SimpleNamespace(
        **runpy.run_path(str(Path(__file__).with_name("gateway_boundary2.py")))
    )
    f = boundary.f
    sys.addaudithook(f.guard)
    base = Path(sys.argv[1]).resolve()
    for name in ("inference_profiles.py", "cli.py", "__init__.py"):
        assert (
            hashlib.sha256((base / "server_control" / name).read_bytes()).hexdigest()
            == f.DIGEST["work/server_control/" + name]
        )
    sys.path.insert(0, str(base))
    from server_control import inference_proxy as api

    assert Path(api.__file__).resolve().parent == base / "server_control"
    print("handler", hashlib.sha256(Path(api.__file__).read_bytes()).hexdigest())
    asyncio.run(run())
    assert f.COUNTS["blocked"] == 0
