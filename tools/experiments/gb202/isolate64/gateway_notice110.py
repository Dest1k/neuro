"""Offline client contract. Pass the original fixture directory or --staged DIR.

Use the same AF_UNIX harness for both revisions. Simulate the text source
and the denied profile. The staged run also checks registry outcomes for
delivery and disconnect. Neither test reaches the site or installs a gateway.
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


async def main(candidate, staged):
    lab = f.Lab(candidate)
    await lab.exercise(notice110)
    if staged:
        a = lab.gateway.admission
        assert (a.admitted, a.completed, a.refused, a.unknown, len(a.live)) == (1, 1, 1, 0, 0)
        lab = f.Lab(candidate)
        await lab.exercise(f.incomplete_delivery)
        a = lab.gateway.admission
        assert (a.admitted, a.completed, a.refused, a.unknown, len(a.live)) == (1, 0, 0, 1, 0)
        print("registry: delivered=1, disconnect classified unknown=1")


def staged_handler(base):
    for name in ("inference_profiles.py", "cli.py", "__init__.py", "inference_proxy.py"):
        p = base / "server_control" / name
        expected = ("c58c23eaabbc5fa9a39141c091478c94f9890e6c573578bcdb108c7c437c16eb"
                    if name == "inference_proxy.py" else f.DIGEST["work/server_control/" + name])
        assert p.resolve() == p and hashlib.sha256(p.read_bytes()).hexdigest() == expected
    sys.path.insert(0, str(base))
    try:
        from server_control import inference_proxy
    finally:
        sys.path.pop(0)
    assert Path(inference_proxy.__file__).resolve() == base / "server_control/inference_proxy.py"
    return inference_proxy


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.no_site
    fixture = Path(__file__).with_name("gateway_residue64.py")
    assert hashlib.sha256(fixture.read_bytes()).hexdigest() == (
        "e1ce6984acd427b040942ba9390b01397ef0dec839445041bd3689a7de862db8"
    )
    f = SimpleNamespace(**runpy.run_path(str(fixture)))
    sys.addaudithook(f.guard)
    staged = sys.argv[1:2] == ["--staged"]
    assert len(sys.argv) == (3 if staged else 2)
    root = Path(sys.argv[-1]).resolve()
    candidate = staged_handler(root) if staged else f.fixtures(root)[1]
    asyncio.run(main(candidate, staged))
    assert f.COUNTS["blocked"] == 0 and f.COUNTS["unix"] > 0
    print("PASS", "notice110", "AF_UNIX sockets", f.COUNTS["unix"],
          "unexpected operations", f.COUNTS["blocked"])
