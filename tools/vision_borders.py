"""Synthetic-only vision trials. No endpoint, credentials, or live transport.

See docs/vision-borders.md for upstream question sources, limits and scoring.
"""
import base64
from dataclasses import dataclass, replace
from functools import lru_cache
import hashlib
from io import BytesIO
from itertools import permutations
import json
import math
import os
from pathlib import Path
import re
import stat

if __package__:
    from . import vision_positions as positions
    from .vision_scenes import scenes
else:
    import vision_positions as positions
    from vision_scenes import scenes


PALETTE = {"RED": (255, 0, 0), "GREEN": (0, 255, 0),
           "BLUE": (0, 0, 255), "YELLOW": (255, 255, 0)}
BORDERS = ("none", "white", "black")
SCALES = (576, 64)


def _encode(image):
    data = BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


@lru_cache(maxsize=8)
def _card(size, name):
    from PIL import Image
    return _encode(Image.new("RGB", (size, size), PALETTE[name]))


@lru_cache(maxsize=128)
def _ring(png, border):
    """Only for these RGB fixtures. Never resize or pad an image."""
    if border == "none":
        return png
    from PIL import Image, ImageDraw
    with Image.open(BytesIO(png)) as image:
        if image.mode != "RGB" or image.width != image.height or image.width not in SCALES:
            raise ValueError("unexpected fixture")
        ink = {"white": (255, 255, 255), "black": (0, 0, 0)}[border]
        last = image.width - 1
        ImageDraw.Draw(image).rectangle((0, 0, last, last), outline=ink, width=1)
        return _encode(image)


def _png_part(png):
    data = base64.b64encode(png).decode("ascii")
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}


def _text(string):
    return {"type": "text", "text": string}


@dataclass(frozen=True)
class Trial:
    family: str
    variant: str
    size: int
    border: str
    originals: tuple
    question: str
    expected: str
    position: positions.Case | None = None

    def __post_init__(self):
        if self.size not in SCALES or self.border not in BORDERS or not self.originals:
            raise ValueError("invalid trial")

    @property
    def key(self):
        return f"{self.family}-{self.variant}-{self.size}-{self.border}"

    def images(self):
        return tuple(_ring(image, self.border) for image in self.originals)

    def request(self, model):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("missing model")
        images = self.images()
        if self.position is not None:
            # Preserve the wording, options and original PNG bytes of the 64px baseline.
            request = self.position.request(model)
            parts = request["messages"][0]["content"]
            parts[:-1] = [_png_part(im) for im in images]
            return request
        single = self.family == "top1"
        parts = [_text("Check #107.2. This request contains 2 image(s).")] if single else []
        for j, im in enumerate(images, 1):
            parts.extend((_text(f"Image {j}:" if single else f"Picture {j}: "), _png_part(im)))
        parts.append(_text(self.question))
        body = dict(model=model, messages=[dict(role="user", content=parts)],
                    seed=1214, reasoning_effort="none", max_tokens=80)
        if single:
            body.update(max_tokens=1, logprobs=True, top_logprobs=10, return_token_ids=True)
        return body


def _variants(trial):
    for color in BORDERS:
        yield replace(trial, border=color)


def external(size=576):
    """HF discussion 21, plus the single-token control from NVIDIA issue 1116."""
    if type(size) is not int or size not in SCALES:
        raise ValueError("unsupported resolution")
    for n in (2, 4):
        question = ("Identify the color at the center of each picture. "
                    f"Give exactly {n} English words in input order, separated by commas.")
        for names in permutations(PALETTE, n):
            yield from _variants(Trial("sequence", "-".join(names), size, "none",
                                       tuple(_card(size, c) for c in names),
                                       question, ",".join(names)))
    yield from _variants(Trial("top1", "green-yellow", size, "none",
                               (_card(size, "GREEN"), _card(size, "YELLOW")),
                               "What is the solid background color in image 2 only? "
                               "Answer with a single English word.", "YELLOW"))


def local():
    for n in positions.SIZES:
        for case in positions.matrix(n):
            key = f"{n}-{case.change}-{case.question}"
            yield from _variants(Trial("positions", key, 64, "none", tuple(case.images()),
                                       "", case.expected, case))


def practical(size=576):
    """Single-image baseline plus both orders of each pair, asking about image 2."""
    groups = {}
    for family, variant, png, question, answer in scenes(size):
        groups.setdefault(family, []).append((variant, png, question, answer))
    for family, pair in groups.items():
        if len(pair) != 2 or pair[0][2] != pair[1][2] or pair[0][3] == pair[1][3]:
            raise ValueError("bad practical pair")
        for (v, image, question, answer), (other, distractor, _, _) in permutations(pair):
            yield from _variants(Trial(family, v, size, "none", (image,), question, answer))
            yield from _variants(Trial(family, other + v, size, "none", (distractor, image),
                                       "Consider only picture 2. " + question, answer))


def matrix():
    for size in SCALES:
        yield from external(size)
        yield from practical(size)
    yield from local()


def _grade(trial, value):
    """Measure content independently of case, delimiters and surrounding space."""
    if not isinstance(value, str):
        return dict(format_ok=False, content_ok=None, parsed=None)
    expected = trial.expected.split(",")
    if trial.family in ("sequence", "top1", "positions", "photo"):
        alphabet = (positions.GLYPHS if trial.position and trial.position.question in positions.GLYPHS
                    else (*positions.RGB, "WHITE", "BLACK", "PINK", "BROWN", "GRAY", "GREY"))
        allowed = "(?:" + "|".join(alphabet) + ")"
    else:
        allowed = {"board": r"[A-Z][0-9]+", "scan": r"[0-9]+", "document": r"[0-9]+"}[trial.family]
    pieces = re.findall(r"\w+", value.upper())
    recognized = all(re.fullmatch(allowed, x) for x in pieces)
    parsed = ",".join(pieces) if recognized and pieces else None
    content = (parsed == trial.expected) if parsed is not None else None
    if trial.family == "positions":
        formatted = bool(re.fullmatch(",".join([allowed] * len(expected)), value.strip()))
    else:
        formatted = bool(re.fullmatch(r"\s*,\s*".join([allowed] * len(expected)),
                                      value.strip().upper()))
    return dict(format_ok=formatted, content_ok=content, parsed=parsed)


def score(trial, response):
    """Keep the original answer even when it cannot be scored."""
    if not isinstance(response, dict):
        raise ValueError("expected a decoded response object")
    choices = response.get("choices")
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 else None
    choice = choice if isinstance(choice, dict) else {}
    message = choice.get("message")
    message = message if isinstance(message, dict) else {}
    content = message.get("content")
    reason = choice.get("finish_reason")
    status = "ok"
    top = trial.family == "top1"
    if (response.get("error") is not None or message.get("role") != "assistant"
            or message.get("refusal") or message.get("function_call") is not None
            or message.get("tool_calls") not in (None, []) or not isinstance(content, str)):
        status = "protocol"
    elif reason == "length" and not top:
        status = "truncated"
    elif reason not in (("stop", "length") if top else ("stop",)):
        status = "protocol"
    ranking = sampled_id = sampled_logprob = sampled_content_ok = None
    if top and status == "ok":
        sampled_content_ok = _grade(trial, content)["content_ok"]
        ids = choice.get("token_ids")
        if isinstance(ids, list) and len(ids) == 1 and type(ids[0]) is int and ids[0] >= 0:
            sampled_id = ids[0]
        try:
            token, = choice["logprobs"]["content"]
            if not isinstance(token, dict):
                raise ValueError
            prob = token.get("logprob")
            if type(prob) in (int, float) and math.isfinite(prob) and prob <= 0:
                sampled_logprob = prob
            items = token["top_logprobs"]
            if not isinstance(items, list) or not items or not all(
                    isinstance(item["token"], str) and type(item["logprob"]) in (int, float)
                    and math.isfinite(item["logprob"]) and item["logprob"] <= 0 for item in items):
                raise ValueError
            ranking = sorted(((i["token"], i["logprob"]) for i in items),
                             key=lambda pair: pair[1], reverse=True)
            if len(ranking) > 1 and ranking[0][1] == ranking[1][1]:
                status = "tied"
        except (ValueError, KeyError, TypeError, OverflowError):
            status = "missing_logprobs"
    value = ranking[0][0] if ranking else content
    result = (_grade(trial, value) if status == "ok"
              else dict(format_ok=None, content_ok=None, parsed=None))
    return dict(answer=content, finish_reason=reason, status=status, ranking=ranking,
                sampled_id=sampled_id, sampled_logprob=sampled_logprob,
                sampled_content_ok=sampled_content_ok,
                exact=(value == trial.expected) if status == "ok" else None, **result)


def _digest(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                     allow_nan=False).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def capture(trial, model, exchange, folder, *, stack, run, phase, caches):
    """One synthetic attempt. The caller supplies an approved exchange and private directory.

    exchange(request, *, caches, phase) follows vision_positions.probe. An existing
    record (including an interrupted one) always blocks a second send.
    """
    folder = Path(folder)
    st = folder.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077
            or not isinstance(run, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", run)
            or stack not in ("A", "B", "C") or phase not in ("first", "repeat", "after_one")
            or type(caches) is not tuple or len(caches) != 2 or not all(type(v) is bool for v in caches)):
        raise ValueError("invalid private capture or conditions")
    request = trial.request(model)
    info = dict(schema="neuro.vision.border.v1", stack=stack, run=run, phase=phase,
                model=model, trial=trial.key, expected=trial.expected, caches=list(caches),
                input_sha256=positions._input_sha256(request),
                png_sha256=[hashlib.sha256(im).hexdigest() for im in trial.images()])
    key = _digest([run, stack, trial.key, phase, caches])
    fd = os.open(folder / (key + ".jsonl"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        def save(data):
            out.write(json.dumps(data, ensure_ascii=True, allow_nan=False) + "\n")
            out.flush()
            os.fsync(out.fileno())
        save(info)
        response, observed, prefix, mm = exchange(request, caches=caches, phase=phase)
        # Keep synthetic answer strings verbatim, even for an inconsistent cache report.
        choices = response.get("choices") if isinstance(response, dict) else None
        answers = [c["message"].get("content") for c in choices
                   if isinstance(c, dict) and isinstance(c.get("message"), dict)
                   ] if isinstance(choices, list) else []
        save(dict(answers=answers))
        graded = score(trial, response)
        prompt = response.get("prompt_token_ids")
        usage = response.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        tokens = usage.get("prompt_tokens")
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        actual = (list(observed) if type(observed) is tuple and len(observed) == 2
                  and all(type(v) is bool for v in observed) else None)
        valid = (actual == list(caches)
                 and (cached is None or (type(cached) is int and cached >= 0 and
                                         (prefix is None or cached == prefix)
                                         and (caches[0] or cached == 0)
                                         and (type(tokens) is int and cached <= tokens)))
                 and (prompt is None or (type(prompt) is list and len(prompt) > 0
                                         and all(type(i) is int and i >= 0 for i in prompt)
                                         and (tokens is None or len(prompt) == tokens)))
                 and all(n is None or (type(n) is int and n >= 0 and (enabled or not n))
                         for n, enabled in zip((prefix, mm), caches))
                 and (mm is None or mm <= len(trial.originals))
                 and (tokens is None or (type(tokens) is int and tokens >= 0
                                         and (prefix is None or prefix <= tokens)))
                 and positions._input_sha256(request) == info["input_sha256"]
                 and request.get("model") == model)
        record = dict(info, **graded, prompt_tokens=tokens, observed=actual,
                      usage_cached_tokens=cached,
                      prompt_sha256=_digest(prompt) if isinstance(prompt, list) and prompt else None,
                      cached_tokens=prefix, cached_images=mm, conditions_ok=valid)
        save(record)
        return record


def compare(trials, records):
    """One homogeneous block. Require each control and both treatments exactly once."""
    plan = {}
    groups = {}
    controls = {}
    for trial in trials:
        if trial.key in plan:
            raise ValueError("duplicate planned trial")
        identity = (trial.family, trial.size, len(trial.originals), trial.variant)
        control = replace(trial, border="none")
        if controls.setdefault(identity, control) != control:
            raise ValueError("inconsistent unmodified controls")
        plan[trial.key] = trial
    context = None
    used = set()
    for row in records:
        key = row["trial"]
        if key not in plan or key in used:
            raise ValueError("unexpected record")
        used.add(key)
        trial = plan[key]
        scope = (row["stack"], row["model"], row["run"], row["phase"], tuple(row["caches"]))
        if (row.get("schema") != "neuro.vision.border.v1" or row["conditions_ok"] is not True
                or row["observed"] != row["caches"]
                or (context is not None and context != scope)
                or row["input_sha256"] != positions._input_sha256(trial.request(row["model"]))
                or row["png_sha256"] != [hashlib.sha256(im).hexdigest() for im in trial.images()]
                or row["expected"] != trial.expected):
            raise ValueError("inconsistent conditions or input")
        if row["status"] == "ok":
            value = row["ranking"][0][0] if trial.family == "top1" else row["answer"]
            if any(row[k] != v for k, v in _grade(trial, value).items()):
                raise ValueError("grade differs from the recorded response")
        elif row["content_ok"] is not None or row["format_ok"] is not None:
            raise ValueError("invalid response received a grade")
        context = scope
        group = (trial.family, trial.size, len(trial.originals), trial.variant)
        groups.setdefault(group, {})[trial.border] = row
    if not used or used != plan.keys() or any(set(g) != set(BORDERS) for g in groups.values()):
        raise ValueError("incomplete set of controls")
    summary = {}
    for (family, size, count, _), group in groups.items():
        hits = [(r["cached_tokens"], r["cached_images"]) for r in group.values()]
        unknown = any(None in h for h in hits)
        no_hits = all(h == (0, 0) for h in hits)
        prompts = [r["prompt_sha256"] for r in group.values()]
        mismatch = any(len({r[k] for r in group.values() if r[k] is not None}) > 1
                       for k in ("prompt_sha256", "prompt_tokens"))
        for border, row in group.items():
            bucket = summary.setdefault((family, size, count, border),
                                        dict(total=0, correct=0, format_errors=0, wrong=0, strict=0,
                                             zero_hits=0, unknown_cache=0, different_cache=0,
                                             prompt_mismatch=0, unknown_prompt=0,
                                             sampled_correct=0, sampled_scored=0,
                                             unresolved=0, improved=0, regressed=0, comparable=0))
            bucket["total"] += 1
            bucket["zero_hits"] += no_hits
            bucket["unknown_cache"] += unknown
            bucket["different_cache"] += not unknown and len(set(hits)) > 1
            bucket["prompt_mismatch"] += mismatch
            bucket["unknown_prompt"] += None in prompts
            if family == "top1" and row["sampled_content_ok"] is not None:
                sampled = _grade(plan[row["trial"]], row["answer"])["content_ok"]
                if sampled is not row["sampled_content_ok"]:
                    raise ValueError("sample grade differs from the recorded response")
                bucket["sampled_scored"] += 1
                bucket["sampled_correct"] += sampled
            base, value = group["none"]["content_ok"], row["content_ok"]
            bucket["format_errors"] += row["format_ok"] is False
            bucket["correct"] += value is True
            bucket["strict"] += value is True and row["format_ok"] is True
            bucket["wrong"] += value is False
            bucket["unresolved"] += value is None
            if (border != "none" and no_hits and not mismatch
                    and base is not None and value is not None):
                bucket["comparable"] += 1
                bucket["improved"] += base is False and value is True
                bucket["regressed"] += base is True and value is False
    return summary
