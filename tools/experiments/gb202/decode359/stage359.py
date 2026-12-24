# SPDX-License-Identifier: MIT
"""Local build of a fresh synthetic client pair. Never edit a spent release."""
import hashlib
from pathlib import Path


PINS = {
    "client.py": "7011f4031159ccc8150ce6b69e4edc0d41c32f0fe8c224c2b97cc6edae4ab5d6",
    "one.py": "44578f7f111b35bdf22770d02a4ebd2b4b55427c71d4aadb0d719719e86326fb",
}


def once(text, key, value):
    if text.count(key) != 1:
        raise ValueError("unexpected client revision")
    return text.replace(key, value)


def prepare(original, destination):
    """Output remains isolated. The operator supplies unchanged dependencies."""
    data = {}
    for name, pin in PINS.items():
        raw = (original / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError("unexpected client revision")
        data[name] = raw.decode()
    c = data["client.py"]
    c = once(c, "def _stream(blocks, now, result, max_tokens, request_id):",
             "def _stream(blocks, now, result, max_tokens, request_id, tap):")
    c = once(c, "            samples.append([stamp, count])",
             """            samples.append([stamp, count])
            if reason is not None:
                tap(b'Z', stamp)
            elif content.strip():
                tap(b'T', stamp, count)""")
    c = once(c, "marker_until_ns, clock, result):", "marker_until_ns, clock, result, tap):")
    c = once(c, '    result["sent_ns"] = wire.now()',
             '    result["sent_ns"] = wire.now()\n    tap(b"S", result["sent_ns"])')
    c = once(c, "wire.now, result, max_tokens, request_id)",
             "wire.now, result, max_tokens, request_id, tap)")
    c = once(c, "*, marker_until_ns, clock=_boot_ns):", "*, marker_until_ns, tap, clock=_boot_ns):")
    c = once(c, "marker_until_ns, clock, result)", "marker_until_ns, clock, result, tap)")
    o = once(data["one.py"], "import client\n", "import client\nfrom tap359 import Emitter\n")
    o = once(o, "permission, marker_until_ns=until)", "permission, marker_until_ns=until, tap=Emitter(channel))")
    o = once(o, "still, *, handoff):", "still, *, handoff, capture):")
    o = once(o, "            data=response(deadline)", """            data=response(deadline)
            while data[:1] in (b'S', b'T', b'Z'):
                capture.feed(data, clock())
                data=response(deadline)
            capture.close()""")
    o = once(o, "        finally:\n            a.close()", """        finally:
            capture.close()
            a.close()""")
    files = {"client.py": c, "one.py": o, "tap359.py": Path(__file__).with_name("tap359.py").read_text()}
    for name, value in files.items():
        compile(value, name, "exec")
    destination.mkdir(mode=0o700)
    for name, value in files.items():
        with (destination / name).open("xb") as f:
            f.write(value.encode())
    return {name: hashlib.sha256(value.encode()).hexdigest() for name, value in files.items()}
