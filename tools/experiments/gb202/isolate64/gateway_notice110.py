"""Offline client contract for the a2167a60 gateway through the old AF_UNIX fixture.

One sequential Lab scenario: while closed, an allowed request gets the configured
Russian JSON notice as 503 with one Retry-After and exact Content-Length; no
authentication still gives 401 and a denied source gives 403 without leaking the
notice; no case dispatches to the engine. After reopening, the same allowed
bytes are delivered in full. Only _notice_text and profiles.resolve are patched.
This does not exercise live connections, gateway replacement, or active uploads.
"""
import asyncio
import hashlib
import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


async def notice110(lab):
    wire = b"".join(f.request())
    message = "Шлюз обслуживается. Повторите запрос позже."
    assert message != lab.api.DEFAULT_NOTICE
    lab.closed = True

    def no_notice(data):
        markers = (
            message.encode("utf-8"),
            json.dumps(message).encode("ascii")[1:-1],
        )
        assert b"scheduled_maintenance" not in data
        assert all(marker not in data for marker in markers), data

    with patch.object(lab.api, "_notice_text", lambda *_: message):
        unauthorized = await lab.begin(b"".join(f.request(auth=False)))
        response = await unauthorized.recv()
        assert response.startswith(b"HTTP/1.1 401 "), response[:80]
        no_notice(response)

        with patch.object(
            lab.gateway.profiles,
            "resolve",
            side_effect=lab.api.SourceNotAllowed("synthetic source denied"),
        ):
            denied = await lab.begin(wire)
            response = await denied.recv()
        assert response.startswith(b"HTTP/1.1 403 "), response[:80]
        no_notice(response)

        ordinary = await lab.begin(wire)
        response = await ordinary.recv()
        f.maintenance(response, message)
        head, body = response.split(b"\r\n\r\n", 1)
        headers = head.split(b"\r\n")
        retries = [line for line in headers if line.lower().startswith(b"retry-after:")]
        lengths = [line for line in headers if line.lower().startswith(b"content-length:")]
        assert len(retries) == 1, retries
        assert lengths == [b"Content-Length: %d" % len(body)], lengths
        assert not lab.events and lab.drained()

    lab.closed = False
    fresh = await lab.begin(wire)
    f.delivered(await fresh.recv())
    assert lab.events.count("dispatch:" + f.CHAT) == 1 and lab.drained()


async def main(candidate):
    await f.Lab(candidate).exercise(notice110)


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
    print("PASS", "notice110", "AF_UNIX sockets", f.COUNTS["unix"],
          "unexpected operations", f.COUNTS["blocked"])
