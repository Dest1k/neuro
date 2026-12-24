def _valid_name(name):
    if type(name) is not str or not name:
        return False
    for character in name:
        code = ord(character)
        if character.isspace() or code < 32 or code == 127 or 128 <= code <= 159:
            return False
    return True


def align_ids(expected, actual, before, after):
    if type(expected) is not tuple or not expected:
        raise ValueError
    if type(actual) is not tuple or len(actual) != len(expected):
        raise ValueError

    names = set()
    for pair in expected:
        if type(pair) is not tuple or len(pair) != 2:
            raise ValueError
        level, name = pair
        if type(level) is not int or not 1 <= level <= 255:
            raise ValueError
        if not _valid_name(name):
            raise ValueError
        names.add(name)

    for pair in actual:
        if type(pair) is not tuple or len(pair) != 2:
            raise ValueError
        level, identifier = pair
        if type(level) is not int or not 1 <= level <= 255:
            raise ValueError
        if type(identifier) is not int or not 1 <= identifier <= (1 << 64) - 1:
            raise ValueError

    if type(before) is not dict or type(after) is not dict:
        raise ValueError
    if len(before) != len(names) or len(after) != len(names):
        raise ValueError
    for mapping in (before, after):
        for key, identifier in mapping.items():
            if type(key) is not str or key not in names:
                raise ValueError
            if type(identifier) is not int or not 1 <= identifier <= (1 << 64) - 1:
                raise ValueError
        if set(mapping.keys()) != names:
            raise ValueError

    if before != after:
        raise ValueError
    if len(set(before.values())) != len(before):
        raise ValueError

    inverse = {}
    for name, identifier in before.items():
        inverse[identifier] = name

    reconstructed = []
    for pair in actual:
        level, identifier = pair
        if identifier not in inverse:
            raise ValueError
        reconstructed.append((level, inverse[identifier]))

    result = tuple(reconstructed)
    if result != expected:
        raise ValueError
    return result
