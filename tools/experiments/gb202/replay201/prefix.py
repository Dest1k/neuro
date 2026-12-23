"""Same-session verified-prefix replay and a small deterministic line parser."""
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Entry:
    generation: str
    commands: object
    variant: object
    full: object
    tail: object
    prefix: bytes
    state: object


class PrefixReplay:
    """One cache per rank and session; freshness and authority stay outside."""

    def __init__(self):
        self._entry = None
        self.full_calls = 0
        self.tail_calls = 0

    def clear(self):
        self._entry = None

    def replay(self, output, generation, commands, full, tail, *, variant=None):
        if type(output) is not bytes or type(generation) is not str or type(commands) is not dict:
            raise ValueError("invalid replay input")
        entry = self._entry
        hit = (entry is not None and output.endswith(b"\n")
               and generation == entry.generation and commands == entry.commands
               and variant == entry.variant and full is entry.full and tail is entry.tail
               and len(output) >= len(entry.prefix) and output.startswith(entry.prefix))
        if hit:
            self.tail_calls += 1
            state = tail(deepcopy(entry.state), output[len(entry.prefix):])
        else:
            self.full_calls += 1
            state = full(output, generation, commands)
        if output.endswith(b"\n"):
            cached = deepcopy(state)
            self._entry = Entry(generation, cached.commands, deepcopy(variant),
                                full, tail, output, cached)
        return state


@dataclass
class DemoState:
    generation: str
    commands: object
    events: dict
    snapshots: dict
    last_seq: int = 0
    last_tiles: int = 0
    lines: int = 0

    def __deepcopy__(self, memo):
        return DemoState(self.generation, self.commands,
                         deepcopy(self.events), deepcopy(self.snapshots),
                         self.last_seq, self.last_tiles, self.lines)


def _feed(state, output):
    for line in output.splitlines(keepends=True):
        state.lines += 1
        if not line.endswith(b"\n"):
            if line.startswith(b"D "):
                raise ValueError("partial control record")
            continue
        if not line.startswith(b"D "):
            continue
        fields = line.split()
        if (len(fields) != 4 or fields[2] != state.generation.encode("ascii")
                or not fields[1].isdigit() or not fields[3].isdigit()
                or len(fields[1]) > 19 or len(fields[3]) > 19):
            raise ValueError("invalid control record")
        seq, tiles = int(fields[1]), int(fields[3])
        if (seq not in state.commands or seq <= state.last_seq
                or tiles < state.last_tiles or state.commands[seq][2] != 0):
            raise ValueError("inconsistent control record")
        state.events[seq] = (seq,)
        state.snapshots[seq] = state.last_tiles = tiles
        state.last_seq = seq
    return state


def full_demo(output, generation, commands):
    state = DemoState(generation, MappingProxyType(deepcopy(commands)), {}, {})
    return _feed(state, output)


def tail_demo(state, output):
    return _feed(state, output)
