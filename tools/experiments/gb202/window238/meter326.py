# SPDX-License-Identifier: MIT
"""Offline sizing of an audit timing candidate. No release or operator entry."""
import ast
import base64
import bz2
from hashlib import sha256
from inspect import getsource
import json
import time
from types import SimpleNamespace

from tools.experiments.gb202.window238 import poll301, session
from tools.experiments.gb202.window238.checkbytes import checkbytes
from tools.experiments.gb202.window238.selftime import selftime

READY = "88f416c751367e3c271b92e03afa50234958a6a17e082a0fca05160c8b91d260"


class Meter326:
    def __init__(self, epoch):
        self.epoch, self.spans, self.rows = epoch, [], []

    def start(self):
        self.spans.append([])
        self.base = time.perf_counter_ns(), time.thread_time_ns()
        self.mark(1)

    def mark(self, tag):
        self.spans[-1].append([tag, time.perf_counter_ns() - self.base[0],
                               time.thread_time_ns() - self.base[1]])

    def call(self, tag, func, *args, **kwargs):
        self.mark(tag)
        try:
            return func(*args, **kwargs)
        finally:
            self.mark(-tag)

    def view(self, audit):
        from functools import partial
        from types import FunctionType
        f = audit._audit
        ns = f.__globals__.copy()
        for tag, name in enumerate(('_commands', '_read_output', '_record_bytes', '_progress'), 2):
            ns[name] = partial(self.call, tag, ns[name])
        local = FunctionType(f.__code__, ns, f.__name__, f.__defaults__, f.__closure__)
        local.__kwdefaults__ = f.__kwdefaults__
        return SimpleNamespace(_audit=partial(self.call, 9, local),
                               _read_output=ns['_read_output'], _progress=ns['_progress'],
                               FleetGeometry=audit.FleetGeometry)


def attach326(report, meters):
    # Only for the final successful save. Preserve the original for abort.
    data = [1, [[m.epoch, m.spans, m.rows] for m in meters]]
    if 'audit326' in report or len(json.dumps({'audit326': data}, allow_nan=False,
                                              separators=(',', ':')).encode()) > 32768:
        return report
    return dict(report, audit326=data)


def worker(source):
    """Compile a diagnostic variant in memory without importing worker code."""
    session._pin(source, poll301.WORKER)
    once = session._once
    body = getsource(Meter326) + '\n\n' + getsource(attach326)
    source = once(source, 'class Worker:', body + '\n\nclass Worker:')
    source = once(source, 'self.poll301 = []', 'self.poll301 = []\n        self.meters326 = []')
    source = once(source, '            t7 = clock()\n            need(self.once291',
                  '''            t7 = clock()
            tap = Meter326(ticket.epoch)
            self.meters326.append(tap)
            tap.start()
            need(self.once291''')
    source = once(source, '            self.lib.bench_resident_loopback._audit(self.root, self.report, capture=captured)\n            self.once291 = (ticket, (frozen(self.report), captured))',
                  '''            tap.view(self.lib.bench_resident_loopback)._audit(self.root, self.report, capture=captured)
            self.once291 = (ticket, (tap.call(6, frozen, self.report), captured))
            tap.mark(-1)''')
    source = once(source, '            ticket, checkpoint = self.once291',
                  '''            tap = self.meters326[-1]
            tap.start()
            ticket, checkpoint = self.once291''')
    source = once(source, 'clock(), checkpoint, self.lib.bench_resident_loopback)\n            self.fast291.append((ticket.epoch, fast))',
                  '''clock(), checkpoint, tap.view(self.lib.bench_resident_loopback), tap)
            self.fast291.append((ticket.epoch, fast))
            tap.mark(-1)''')
    source = once(source, 'def refresh291(root, report, now, checkpoint, audit):',
                  'def refresh291(root, report, now, checkpoint, audit, tap):')
    source = once(source, 'fast = frozen(report) == seal', 'fast = tap.call(6, frozen, report) == seal')
    source = once(source, '        extend(root, report, now, checkpoint, view)',
                  '        tap.call(8, extend, root, report, now, checkpoint, view, tap)')
    source = once(source, 'def extend(root, report, begin, checkpoint, audit):',
                  'def extend(root, report, begin, checkpoint, audit, tap=None):')
    source = once(source, 'if (frozen(report) != seal',
                  'if ((tap.call(6, frozen, report) if tap else frozen(report)) != seal')
    for why in ('body', 'HOLD'):
        before = f'if not raw.startswith(prefix):\n            raise ValueError("rewritten {why} evidence")'
        source = once(source, before, before.replace('raw.startswith(prefix)',
                      '(tap.call(7, raw.startswith, prefix) if tap else raw.startswith(prefix))'))
    source = once(source, '        for stamp, count, duty in pending + audit._progress(tail, {}):',
                  '''        added = audit._progress(tail, {})
        covered = 0
        for stamp, count, duty in pending + added:''')
    source = once(source, '            last = stamp\n        if begin - last',
                  '''            last = stamp
            if tap:
                covered += 1
        if begin - last''')
    source = once(source, '            raise ValueError("missing HOLD coverage")',
                  '''            raise ValueError("missing HOLD coverage")
        if tap:
            tap.rows.append([tap.epoch, int(key), len(prefix), len(raw), len(pending), len(added), covered])''')
    source = once(source, "        self.saved = save(self.root/'result.json', self.report)\n        self.record('wstop',",
                  "        self.saved = save(self.root/'result.json', attach326(self.report, self.meters326))\n        self.record('wstop',")
    compile(source, '<meter326>', 'exec', dont_inherit=True)
    return source


def sizing(command):
    """Size the actual new worker against the old header. Never emit a command."""
    if type(command) is not bytes or sha256(command).hexdigest() != READY:
        raise ValueError('unexpected reference command')
    encoded, = [n.value.value for n in ast.parse(command).body if isinstance(n, ast.Assign)
                and getattr(n.targets[0], 'id', None) == 'worker' and isinstance(n.value, ast.Constant)]
    modules = json.loads(bz2.decompress(base64.b85decode(encoded)))

    def pack():
        raw = json.dumps(modules, sort_keys=True, allow_nan=False,
                         separators=(',', ':'), ensure_ascii=False).encode()
        compressed = bz2.compress(raw, 9)
        return len(raw), len(compressed), base64.b85encode(compressed)

    if len(modules) != 13 or pack()[2] != encoded.encode():
        raise ValueError('different packing')
    modules['worker25.py'] = worker(modules['worker25.py'])
    raw_size, packed_size, payload = pack()
    size = len(command) - len(encoded) + len(payload)
    code = modules['worker25.py'].encode()
    return dict(worker=len(code), sha256=sha256(code).hexdigest(), raw=raw_size,
                bz2=packed_size, b85=len(payload), fixed_header_ready=size, spare=59999-size,
                fits=len(code) <= 131072 and raw_size < 262144 and size < 60000)


def _pairs(*labels):
    return [v for tag in labels for v in (tag, -tag)]


PAUSE = [1, 9] + _pairs(2, 3, 4, 5) * 4 + [-9, 6, -6, -1]
STILL = [1, 6, -6] + _pairs(3, 7) * 4 + [8, 6, -6] + _pairs(7, 5) * 4 + [-8, -1]


def analyze(report):
    """Only for independently verified, decoded success reports. Never grants access."""
    def need(condition):
        if not condition:
            raise ValueError('incomplete or inconsistent audit trace')

    def group(value, length):
        need(type(value) is list and len(value) == length)
        return value

    def stage(events, pattern, fence, index):
        group(events, len(pattern))
        for row, tag in zip(events, pattern, strict=True):
            need(group(row, 3)[0] == tag)
        totals = selftime(tuple(map(tuple, events)))
        start, stop = fence[index], fence[index + 1]
        need(type(start) is int and type(stop) is int and 0 <= start <= stop < 2**63)
        need(events[-1][1] <= stop - start)
        return totals

    need(type(report) is dict and report.get('finished') is True)
    version, epochs = group(report.get('audit326'), 2)
    need(type(version) is int and version == 1)
    group(epochs, 2)
    fast = group(report.get('fast291'), 2)
    probe = report.get('probe288')
    need(type(probe) is dict)
    fences = group(probe.get('fences'), 2)
    rows, times = [], []
    for i, block in enumerate(epochs):
        epoch, spans, counts = group(block, 3)
        seq, used = group(fast[i], 2)
        f = fences[i]
        need(type(f) is dict and used is True)
        need(all(type(n) is int and n == i + 1 for n in (epoch, seq, f.get('epoch'))))
        pause, still = group(spans, 2)
        times.append((stage(pause, PAUSE, group(f.get('pause'), 10), 7),
                      stage(still, STILL, group(f.get('still'), 8), 4)))
        rows.extend(group(counts, 4))
    totals = checkbytes(rows)
    need(len(json.dumps({'audit326': report['audit326']}, separators=(',', ':')).encode()) <= 32768)
    return totals, tuple(times)
