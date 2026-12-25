# SPDX-License-Identifier: MIT
"""Drain exactly one issued client. No grant, send, retry or admission API."""
import select

def read_result(sock, limit_ns, protect, clock, report):
    def left():
        ns=limit_ns-clock()
        if ns<=0:
            raise TimeoutError("delivery deadline")
        return ns/1_000_000_000

    def receive_final():
        sock.settimeout(left())
        data, _, flags, _=sock.recvmsg(131072)
        if not data:
            raise EOFError("no client result")
        if flags or not data.startswith(b"F") or len(data)<2:
            raise ValueError("invalid client result")
        left()
        return data

    def note(code):
        try:
            report(code)
        except Exception:
            # A missing diagnostic cannot interrupt the accepted transfer.
            pass

    try:
        while True:
            left()
            # Prefer an already queued result even if the caller was revoked.
            if select.select([sock],[],[],0)[0]:
                return receive_final()
            try:
                if protect() is not True:
                    note("guard_false")
            except Exception as exc:
                code="guard_exception"
                # Capture only the module and line belonging to our own source.
                tb=exc.__traceback__
                while tb:
                    name=tb.tb_frame.f_globals.get("__name__")
                    if name in ("probe415","stock415","bridge419","access415","operator415",
                                "pin_guard","return415","service414","status420","coverage415"):
                        code="guard_exception_%s_%d"%(name,tb.tb_lineno)
                    tb=tb.tb_next
                note(code)
            if select.select([sock],[],[],min(.05,left()))[0]:
                return receive_final()

    except (TimeoutError,EOFError,ValueError,OSError) as exc:
        note('timeout' if isinstance(exc,TimeoutError) else
             'eof' if isinstance(exc,EOFError) else 'transport_error')
        raise
