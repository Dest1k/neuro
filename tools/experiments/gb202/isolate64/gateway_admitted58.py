"""Show accepted work before generation ID allocation. Offline socketpair only."""
import asyncio
import hashlib
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import patch


async def check(lab, route):
    # Hold the first request at the existing wait for preprocessing capacity.
    # An event confirms that the handler has already passed the admission check.
    waiting, proceed = asyncio.Event(), asyncio.Event()
    slots = lab.gateway.preprocess_slots
    acquire = slots.acquire

    async def hold():
        waiting.set()
        await proceed.wait()
        return await acquire()

    with (
        patch.object(slots, "acquire", hold),
        patch.object(lab.api, "uuid", SimpleNamespace(uuid4=lab.api.uuid.uuid4)),
        patch.object(lab.api.uuid, "uuid4", wraps=lab.api.uuid.uuid4) as allocate,
    ):
        wire = b"".join(f.request(route))
        first = await lab.begin(wire)
        await waiting.wait()
        lab.closed = True
        assert not first.task.done() and not lab.drained()
        assert not allocate.called and not lab.events and not lab.gateway.pending_completions
        assert all(not g.waiting and not g.active for g in lab.gateway.limiter.gates.values())

        # Same route, same body. The second request must be refused immediately.
        later = await lab.begin(wire)
        f.maintenance(await later.recv())
        assert not first.task.done() and not allocate.called and not lab.events

        proceed.set()
        data = await first.recv()
        if route == f.CHAT:
            f.delivered(data)
            assert allocate.call_count == 1
        else:
            assert data == f.SHORT and not allocate.called
        assert lab.closed and lab.drained()
        assert [x for x in lab.events if x.startswith("dispatch:")] == ["dispatch:" + route]
        print(route, "at close: generation IDs=0, controller calls=0, accepted waiting=1",
              "later=503, first=200, dispatches=1, final IDs=", allocate.call_count)


async def main(candidate):
    for path in (f.CHAT, "/tokenize"):
        async def scenario(lab):
            await check(lab, path)
        await f.Lab(candidate).exercise(scenario)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.no_site
    fixture = Path(__file__).with_name("gateway_residue64.py")
    assert hashlib.sha256(fixture.read_bytes()).hexdigest() == (
        "e1ce6984acd427b040942ba9390b01397ef0dec839445041bd3689a7de862db8"
    )
    f = SimpleNamespace(**runpy.run_path(str(fixture)))
    sys.addaudithook(f.guard)
    _, candidate, _ = f.fixtures(Path(sys.argv[1]).resolve())
    asyncio.run(main(candidate))
    assert f.COUNTS["blocked"] == 0 and f.COUNTS["unix"] > 0
    print("PASS", "AF_UNIX sockets", f.COUNTS["unix"], "unexpected operations", f.COUNTS["blocked"])
