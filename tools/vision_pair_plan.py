"""Offline selection of synthetic requests for matched C runs. Never sends a request."""
import argparse
import hashlib
import json

if __package__:
    from . import vision_borders as vision
else:
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import vision_borders as vision


PARTS = ("edges", "screens", "questions")


def trials(part):
    """Yield (phase, Trial) in identical order for either logits budget."""
    if part in ("edges", "questions"):
        for trial in vision.local():
            if trial.border != "none" or (trial.position.question == "edges") != (part == "edges"):
                continue
            yield "first", trial
            yield "repeat", trial
    elif part == "screens":
        for size in (576, 64):
            external = {(t.family, t.variant, t.border): t for t in vision.external(size)}
            for family, variant in (("top1", "green-yellow"), ("sequence", "GREEN-YELLOW")):
                for border in vision.BORDERS:
                    yield "first", external[family, variant, border]
            for trial in vision.practical(size):
                if trial.variant == "ab":
                    yield "first", trial
    else:
        raise ValueError("unknown vision block")


def records(part):
    """Only request is a model payload. Replace its placeholder model at the caller."""
    for order, (phase, trial) in enumerate(trials(part), 1):
        request = trial.request("fixture")
        yield dict(part=part, order=order, trial=trial.key, phase=phase,
                   input_sha256=vision.positions._input_sha256(request),
                   png_sha256=[hashlib.sha256(png).hexdigest() for png in trial.images()],
                   request=request)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=PARTS)
    for record in records(parser.parse_args().part):
        print(json.dumps(record, separators=(",", ":"), allow_nan=False))
