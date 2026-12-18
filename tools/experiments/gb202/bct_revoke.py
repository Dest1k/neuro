"""Reproduce the BCT1 interruption timeline offline. The archive stays private."""
import argparse
import base64
import hashlib
import json
from pathlib import Path

SHA256 = "6ff1864760109f76bc3ff058c39a14d48fb1b08cd58d403b7dd4ba142c24ca5a"


def require(condition):
    if not condition:
        raise ValueError("unexpected BCT1 evidence")


def summarize(raw):
    require(hashlib.sha256(raw).hexdigest() == SHA256)
    data = json.loads(raw)
    tags = data["tags"]
    order = ["b1", "c1", "t1", "t2", "c2", "b2"]
    require(tags["series"]["order"] == order and data["rc"] is None)
    require("complete" not in tags and [k for k in tags if k.startswith("-")] == ["-b1.start"])
    require(tags["ready"]["devices"] == [0] and tags["mapping"]["ordinal"] == 0)
    require(tags["ready"]["guarded"] == list(range(4)) and tags["ready"]["foreign"] == 0)
    require(all(tags[k]["inv"] == tags["enter"]["inv"]
                for k in ("hold", "ready", "go", "granted", "post", "release")))
    files = {}
    require(set(data["files"]) == {"-b1.stdout", "-b1.stderr", ".nv", ".ctx", ".freq"})
    for key, entry in data["files"].items():
        value = base64.b64decode(entry["data"], validate=True)
        require(hashlib.sha256(value).hexdigest() == entry["sha"])
        files[key] = value
    require(not files["-b1.stdout"] and not files["-b1.stderr"])

    failure, = (r for r in map(json.loads, files[".nv"].splitlines()) if isinstance(r, dict))
    reason, (accept, seen), decision = failure["abort"]
    start, abort = tags["-b1.start"][1], failure["t"][1]
    post, release, restored = (tags[k]["t"][1] for k in ("post", "release", "restored"))
    require(reason == "demand" and tags["granted"]["t"][1] <= tags["series"]["t"][1]
            <= start <= accept <= seen <= decision <= abort < post < release < restored)
    require(failure["t"][0] < tags["ready"]["end"] and accept - start < 2_000_000_000)
    require(tags["hold"]["pid"] != tags["restored"]["pid"]
            and tags["restored"]["gen"] == tags["hold"]["gen"] + 1)

    workers = []
    for lo, hi, cards in map(json.loads, files[".ctx"].splitlines()):
        require(len(cards) == 4 and all(c is None for c in cards[1:]))
        if cards[0] is not None:
            require(start <= lo <= hi < accept)
            workers.append(cards[0][0])
    require(len(set(workers)) == 1)
    first, device, _ = min(tags["firstack"]["events"])
    require(tags["restored"]["t"][0] <= first <= tags["firstack"]["t"][0])
    # Accepted work has only second precision. Never subtract host clock from VM time.
    lower = first - tags["release"]["t"][0]
    return dict(status="revoked", completed_runs=0, gpu0_observations=len(workers),
                start_to_accept_ms=(accept - start) / 1e6,
                accept_to_read_us=(seen - accept) / 1e3,
                accept_to_abort_us=(abort - accept) / 1e3,
                accept_to_post_ms=(post - accept) / 1e6,
                accept_to_release_ms=(release - accept) / 1e6,
                release_to_restored_s=(restored - release) / 1e9,
                first_accepted_gpu=device, release_to_accepted_s=[lower, lower + 1],
                drain_ms=None, rates=None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(summarize(parser.parse_args().archive.read_bytes()), indent=2))
