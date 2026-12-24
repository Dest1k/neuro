# SPDX-License-Identifier: MIT
"""Compare the two service passes on identical, already archived B64 prefixes."""
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from tools import fleet_drain
from tools.experiments.gb202.window238 import meter326, select336

RESULT = "04746392acadca9f3ca5ae57eea0e1b507e7b102771cacee3d738a6f428ecfef"


def verify(ok):
    if not ok:
        raise ValueError("unexpected B64 evidence or service replay mismatch")


def read(path, expected):
    data = path.read_bytes()
    verify(sha256(data).hexdigest() == expected)
    return data


def prepare(root):
    read(Path(fleet_drain.__file__), select336.READER_SHA256)
    doc = json.loads(read(root / "result.json", RESULT))
    counts, _ = meter326.analyze(doc)
    outputs = [read(root / str(i) / "output", doc["output_sha256"][str(i)]) for i in range(4)]
    first = next(p["frame"] for p in doc["phases"] if p["name"] == "warm_hold")
    for number, (_, _, rows) in enumerate(doc["audit326"][1]):
        frames = doc["frames"][:first + number + 1]
        cases = []
        for epoch, rank, length, second, *_ in rows:
            key = str(rank)
            verify(rank == len(cases) and epoch == number+1)
            raw = outputs[rank][:length]
            verify(len(outputs[rank]) >= second >= length and raw.endswith(b"\n"))
            commands = fleet_drain._commands(frames, rank, key)
            generation = doc["drain_generations"][key]
            events, snapshots = fleet_drain._record_bytes(raw, commands, generation=generation)
            seq = frames[-1]["sequences"][key]
            verify(seq in snapshots and seq == max(events))
            cases.append((raw, commands, generation))
        verify(len(cases) == 4 and sum(len(x[0]) for x in cases) == counts[number][0])
        yield cases


def sample(cases, candidate):
    start = perf_counter_ns()
    answers = [fleet_drain._record_bytes(select336.service_input(data) if candidate else data,
                                         commands, generation=gen)
               for data, commands, gen in cases]
    return perf_counter_ns() - start, answers


def compare(cases):
    expected = sample(cases, False)[1]
    verify(sample(cases, True)[1] == expected)
    pairs = []
    for i in range(20):
        row = [0, 0]
        for candidate in (i % 2, 1 - i % 2):
            duration, answers = sample(cases, candidate)
            verify(answers == expected)
            row[candidate] = duration
        pairs.append(row)
    reduced = [select336.service_input(data) for data, _, _ in cases]
    return dict(input_bytes=sum(len(data) for data, _, _ in cases),
                service_bytes=sum(map(len, reduced)),
                all_lines=sum(len(data.splitlines()) for data, _, _ in cases),
                service_lines=sum(len(data.splitlines()) for data in reduced),
                pairs_ns=pairs, faster=sum(b < a for a, b in pairs),
                order_medians_ns=[[median(row[j] for row in pairs[i::2]) for j in (0, 1)]
                                  for i in (0, 1)])


if __name__ == "__main__":
    print(json.dumps([compare(cases) for cases in prepare(Path(sys.argv[1]))], indent=2))
