# SPDX-License-Identifier: MIT
"""Build a serial pre-body cancellation candidate in memory. No deployment."""

from hashlib import sha256


BASE_SHA256 = "1f288701ea0025ff34cb58a656b11ba8f962cf7957d54a4b54d5595568f17ba1"
RESULT_SHA256 = "b13e700b4441561addd56f7b5693344318b7dfbe0f75360445ab0c3ceb4106d6"


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("ambiguous or missing gateway fragment")
    return source.replace(old, new, 1)


def _accounting(text):
    text = _once(text, "        self.admitted = self.completed", """        self.cancelled = 0
        self.cancelled_slot = None
        self.admitted = self.completed""")
    text = _once(text, """    def finish(self, token, complete):
        self.live.remove(token)
        if complete is True:""", """    def finish(self, token, complete, cancelled_slot=None):
        self.live.remove(token)
        if cancelled_slot is not None and complete is False:
            self.cancelled += 1
            self.cancelled_slot = cancelled_slot
        elif complete is True:""")
    text = _once(text, "self.completed + self.unknown + len(self.live)",
                 "self.completed + self.cancelled + self.unknown + len(self.live)")
    text = _once(text, '            "admitted": self.admitted,', '''            "admitted": self.admitted,
            **({"cancelled": self.cancelled, "cancelled_slot": self.cancelled_slot}
               if self.cancelled else {}),''')
    for end in (" + len(admission.live) == admission.admitted", " == admission.admitted"):
        text = _once(text, "admission.completed + admission.unknown" + end,
                     "admission.completed + admission.cancelled + admission.unknown" + end)
    return text


def _witness(text):
    # The control file may already be retired. Use the exact bytes authenticated
    # at admission. A new marker can never substitute for this one.
    start = "    def decide(self, admission, decision, *, pending, match):"
    return _once(text, start, '''    def first_serial_eof(self, gateway, token, bound, generation):
        import hashlib
        admission = gateway.admission
        if (generation != gateway.generation or len(self.spent) != 1
                or self.spent.get(bound[5]) is not token or admission.live != {token}
                or self.marker != bound[4] or admission.interval != bound[0]
                or not self.current(admission, bound[0], len(gateway.pending_completions))
                or _maintenance_interval() != bound[0]):
            return None
        # Same representation as the private operator's slot receipt.
        encoded = json.dumps(bound[3].decode("ascii"), separators=(",", ":"))
        return hashlib.sha256(encoded.encode("ascii")).hexdigest()

''' + start)


def _handler(text):
    text = _once(text, """        length: int,
    ) -> bytes:
        chunks = [initial]""", """        length: int,
        *, first_serial=False,
    ) -> bytes | None:
        chunks = [initial]""")
    text = _once(text, '''            if not chunk:
                raise BadRequest("incomplete_body")''', '''            if not chunk:
                if first_serial and chunk == b"" and not initial and remaining == length:
                    return None
                raise BadRequest("incomplete_body")''')
    text = _once(text, "        token_id = None\n", """        token_id = None
        serial_eof = None
        cancelled_slot = None
""")
    text = _once(text, "                    body = await self._read_body(reader, initial_body, length)",
                 '''                    first_serial = (binding is not None and len(binding) == 6
                                    and binding[3].startswith(b"live19 serial ")
                                    and len(self.control_slot.spent) == 1)
                    body = await self._read_body(reader, initial_body, length,
                                                 first_serial=first_serial)
                    if body is None:
                        # No payload decoder, reservation, renderer or upstream ran.
                        serial_eof = admitted_generation
                        return''')
    text = _once(text, "                    token_id, refusal = self.control_slot.decide(",
                 """                    admitted_generation = self.generation
                    token_id, refusal = self.control_slot.decide(""")
    return _once(text, """            finally:
                if token_id is not None:
                    self.admission.finish(token_id, complete)""", """                if (serial_eof is not None and client_closed and not transmitted
                        and not request_id and not backend_pending and upstream_writer is None
                        and not asyncio.current_task().cancelling()):
                    cancelled_slot = self.control_slot.first_serial_eof(
                        self, token_id, binding, serial_eof)
            finally:
                if token_id is not None:
                    self.admission.finish(token_id, complete, cancelled_slot)""")


def transform(source: bytes) -> bytes:
    """Accept only the exact WINDOW238 result. Do not execute module startup."""
    if type(source) is not bytes or sha256(source).hexdigest() != BASE_SHA256:
        raise ValueError("unexpected gateway source")
    candidate = _handler(_witness(_accounting(source.decode()))).encode()
    if sha256(candidate).hexdigest() != RESULT_SHA256:
        raise ValueError("unexpected gateway result")
    compile(candidate, "<abort420>", "exec", dont_inherit=True)
    return candidate
