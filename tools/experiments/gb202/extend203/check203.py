"""Offline differential replay only, using the uncredited B38 archive."""
from copy import deepcopy
import itertools
import json
from pathlib import Path
import runpy
import statistics
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from compose203 import compose, digest, read_kit
from coverage204 import hold_until


def cover_test():
    cases = 0
    for times in itertools.combinations(range(1, 13), 4):
        for duties in itertools.product((0, 1000), repeat=4):
            samples = list(zip(times, [1] * 4, duties))
            valid = []
            for t in range(4, 17):
                rows = [(s, d) for s, n, d in samples if 3 <= s < t]
                stamps = [3] + [s for s, d in rows] + [t]
                if (len(rows) >= 2 and not any(d for s, d in rows)
                        and max(b - a for a, b in zip(stamps, stamps[1:])) <= 3):
                    valid.append(t)
            interval = hold_until(samples, 3, 1, 3)
            assert ([] if interval is None else list(range(interval[0], interval[1]+1))) == valid
            cases += 1
    print("COVER204 vs enumeration", cases)


def check(base, out, archive, root):
    files = read_kit(out, digest((out / "SHA256SUMS").read_bytes()))
    assert files == compose(base, out)
    assert files["./package/live19_miner"] == (base / "package/live19_miner").read_bytes()
    old, new = (runpy.run_path(str(p / "test_bundle.py"))["build"] for p in (base, out))
    assert old("A") == new("A")
    left, right = old("B"), new("B")
    assert left.keys() == right.keys()
    assert {k for k in left if left[k] != right[k]} == {"release/worker25.py"}
    assert right["release/worker25.py"] == (out / "worker25.py").read_bytes()

    sys.path[:0] = [str(out), str(out / "package")]
    import worker25 as mod
    import bench_resident_loopback as audit
    import fanout
    import inference_control as gate
    for module in (mod, audit, fanout, gate):
        assert out in Path(module.__file__).resolve().parents
    raw = (archive / "result.json").read_bytes()
    assert digest(raw) == "4d9ae4ffd70c109b4416c937ad8481e6752defc89b4709e05146af3e5eb656b0"
    report = json.loads(raw)
    assert report["aborted_at"] == "resume" and not report["finished"]
    stop = report["frames"].pop()
    assert stop["reason"] == "source-lost" and not any(stop["duty"])
    assert report["phases"][-1]["name"] == "warm_hold"
    phase = report["phases"][-1]
    end = phase["last_ns"]
    begin = report["fresh_end_ns"]
    prior, full, tails = {}, {}, {}
    for key in mod.RANKS:
        path = root / key / "output"
        path.parent.mkdir()
        original = (archive / key / "output").read_bytes()
        valid = original.split(b"NPIPE1 CLOSED", 1)[0].splitlines(keepends=True)
        assert any(line.startswith(b"NDRAIN2 ") for line in valid)
        rows = [line for line in valid if not line.startswith(b"NPROG1 ") or int(line.split()[1]) < end]
        prior[key] = b"".join(rows)
        full[key] = b"".join(valid)
        assert full[key].startswith(prior[key]) and prior[key] != full[key]
        tails[key] = full[key][len(prior[key]):]
        path.write_bytes(prior[key])
    capture = {}
    audit._audit(root, report, capture=capture)
    seal = mod.frozen(report)
    checkpt = (seal, capture)
    for key in mod.RANKS:
        (root / key / "output").write_bytes(full[key])
        proof = phase["workers"][key]
        samples = audit._progress(full[key], {})
        bounds = hold_until(samples, proof["ack_ns"], proof["ack_tiles"])
        assert bounds[0] <= begin <= bounds[1]
    print("B38 archived inputs, HOLD extension, synthetic cut at fresh_end")
    timed = [[], []]
    for _ in range(7):
        start = time.perf_counter_ns()
        audit._audit(root, report, through_ns=begin)
        mid = time.perf_counter_ns()
        mod.extend(root, report, begin, checkpt, audit)
        finish = time.perf_counter_ns()
        timed[0].append((mid - start)/1e6)
        timed[1].append((finish - mid)/1e6)
    print("CPU ms, median and max", [(statistics.median(v), max(v)) for v in timed])

    def verdict(f):
        try:
            f()
        except (ValueError, AssertionError, RuntimeError, OSError):
            return False
        return True

    def compare(expect, t=begin):
        assert verdict(lambda: audit._audit(root, deepcopy(report), through_ns=t)) is expect
        assert verdict(lambda: mod.extend(root, report, t, checkpt, audit)) is expect

    for key in mod.RANKS:
        path = root / key / "output"
        last = capture[key][1]
        tiles = phase["workers"][key]["ack_tiles"]
        def prog(t, n=tiles, duty=0):
            return f"NPROG1 {t} {n} {duty}\n".encode()

        for addition in (prog(last), prog(last+1, tiles-1), prog(last+1, tiles+1),
                         prog(last+1, duty=1000), b"NPIPE1 CLOSED 1\n",
                         b"NDRAIN2 bad\n", b"NRESUME1 bad\n", b"NPROG1 7 x 0\n"):
            path.write_bytes(prior[key] + addition)
            compare(False)
        path.write_bytes(prior[key])
        compare(True, last+200_000_000)
        compare(False, last+200_000_001)
        path.write_bytes(prior[key] + prog(last+100_000_000) + prog(begin, duty=1000))
        compare(True)
        compare(False, begin+1)
        path.write_bytes(b"X" + full[key][1:])
        assert not verdict(lambda: mod.extend(root, report, begin, checkpt, audit))
        path.write_bytes(full[key])
    # Some samples read by the initial replay can already lie past last_ns.
    late = {}
    audit._audit(root, report, capture=late)
    assert all(v[2] for v in late.values())
    mod.extend(root, report, begin, (seal, late), audit)
    for mutate in (lambda r: r["frames"][100]["duty"].__setitem__(1, 0),
                   lambda r: r["drain_generations"].update({"1": "0"*32}),
                   lambda r: r["phases"][-1].update(last_ns=end+1)):
        altered = deepcopy(report)
        mutate(altered)
        assert not verdict(lambda: mod.extend(root, altered, begin, checkpt, audit))
    print("progress, coverage boundary, invalid records, pending rows, prefix, generation OK")

    # Exercise the actual resume entry up to its call to _active, then
    # run the locked positive transition without starting a worker.
    class EndSimulation(Exception):
        pass

    w = object.__new__(mod.Worker)
    w.root, w.report = root, deepcopy(report)
    for name in ("fresh_begin_ns", "fresh_end_ns", "aborted_at"):
        del w.report[name]
    w.frames, w.phases = w.report["frames"], w.report["phases"]
    w.state, w.quit, w.thread = "delivered", Mock(), Mock()
    w.thread.is_alive.return_value = False
    w._ready, w._check = Mock(), Mock()
    w.lib = SimpleNamespace(bench_resident_loopback=audit, fanout=fanout)
    w.hold = Mock()
    w.hold.close_serial.return_value = (2, 6)
    w.gate = SimpleNamespace(_revision=6)
    w.writer, w.pipes = Mock(), {k: Mock() for k in mod.RANKS}
    for writer in w.pipes.values():
        writer.send.return_value = 1322
    tick = [end]
    w.until = begin + 1_000_000_000

    def idle():
        tick[0] = begin
        return True

    def active(name):
        w.state = name
        tick[0] = report["fresh_begin_ns"]
        w._idle()
        w._publish(gate.Decision(1000, False, "test"), 2, None)
        assert w.frames[-1]["duty"] == [1000] * 4
        raise EndSimulation()

    w._active = active
    with patch.object(mod, "clock", side_effect=lambda: tick[0]):
        try:
            w.resume(idle)
        except EndSimulation:
            pass
        else:
            raise AssertionError("missing resume")
    assert w.checkpoint is None and w.thread.join.call_count == 1

    # Real gate, actual frame writer, fake clocks and sinks. No worker launch.
    for age, version, lag, allowed in ((199_999_999, 0, 0, True),
                                        (200_000_000, 0, 0, False),
                                        (160_000_000, 1, 0, False),
                                        (160_000_000, 0, 350_000_000, False)):
        w = object.__new__(mod.Worker)
        w.root, w.report, w.checkpoint = root, deepcopy(report), checkpt
        w.frames = w.report["frames"]
        w.lib = SimpleNamespace(bench_resident_loopback=audit, fanout=fanout)
        w._check, w.state = Mock(), "resume"
        w.writer, w.pipes = Mock(), {k: Mock() for k in mod.RANKS}
        for writer in w.pipes.values():
            writer.send.return_value = 1322
        w.gate = gate.RequestGate(w._publish, gate.Policy())
        w.resume_version = (w.gate._epoch, w.gate._revision + version)
        now = report["fresh_begin_ns"] + age
        if lag:
            # Exercise the actual fanout TTL independently of idle age.
            now = w.frames[-1]["start_ns"] + lag
            w.report["fresh_begin_ns"] = now - age
        w.until = now + 1_000_000_000
        with patch.object(mod, "clock", return_value=now):
            action = w.gate._send(gate.Decision(1000, False, "test"))
        assert w.checkpoint is None and (action.permille == 1000) is allowed
        assert all(wr.send.call_count == int(allowed) for wr in w.pipes.values())
        if not allowed:
            assert w.gate.failed and w.report["publish_error"]["at_ns"] == now
            assert w.report["publish_error"]["line"] and action.reason == "writer-lost"
    print("freshness boundary 200 ms, no stale write, first error preserved")


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("assertions required")
    cover_test()
    with tempfile.TemporaryDirectory() as temp:
        check(*(Path(s).resolve() for s in sys.argv[1:]), Path(temp))
