def _complete_part(data):
    if data.endswith(b"\n"):
        return data
    position = data.rfind(b"\n")
    if position < 0:
        return b""
    return data[:position + 1]


def fragments(advance, parse, previous, raw, edge):
    if type(raw) is not bytes:
        raise ValueError
    if type(edge) is not int or edge < 0:
        raise ValueError
    if b"\r" in raw:
        raise ValueError

    previous_state = None
    if previous is not None:
        if type(previous) is not tuple or len(previous) != 2:
            raise ValueError
        old_raw, old_state = previous
        if type(old_raw) is not bytes:
            raise ValueError
        if type(old_state) is not tuple or len(old_state) != 5:
            raise ValueError
        if type(old_state[0]) is not bytes:
            raise ValueError
        if type(old_state[1]) is not int:
            raise ValueError
        if old_state[1] != edge:
            raise ValueError
        if not raw.startswith(old_raw):
            raise ValueError
        if old_state[0] != _complete_part(old_raw):
            raise ValueError
        previous_state = old_state

    complete = _complete_part(raw)
    new_state = advance(parse, previous_state, complete, edge)
    return raw, new_state
