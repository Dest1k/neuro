"""Offline vision probes. Pure fixtures, one caller-supplied exchange, no I/O."""
import base64
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import itertools
import json
import re
import struct
import zlib


SIZES = (4, 8, 16, 100)
# (prefix cache, multimodal cache), requested outside the model payload.
CACHE_MODES = tuple(itertools.product((False, True), repeat=2))
RGB = {
    "RED": (224, 8, 8), "BLUE": (8, 8, 224), "CYAN": (8, 210, 210),
    "PURPLE": (145, 8, 185), "YELLOW": (224, 224, 8), "GREEN": (8, 192, 8),
    "ORANGE": (224, 112, 8),
}
GLYPHS = {"X": (17, 17, 10, 4, 10, 17, 17), "O": (14, 17, 17, 17, 17, 17, 14)}


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


@lru_cache(maxsize=1024)
def _png(n, pos, color, glyph):
    # A unique shade per (size, position), unchanged by edits elsewhere.
    hi, lo = divmod(100 * SIZES.index(n) + pos - 1, 20)
    r, g, b = RGB[color]
    rgb = bytes((r + lo, g + hi, b))
    row = b"\0" + rgb * 64
    pixels = bytearray(row * 64)
    if glyph:
        for y, bits in enumerate(GLYPHS[glyph]):
            for x in range(5):
                if bits & (16 >> x):
                    for dy in range(8):
                        start = (4 + 8 * y + dy) * len(row) + 1 + (12 + 8 * x) * 3
                        pixels[start:start + 24] = bytes(24)
    header = struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
            + _chunk(b"IDAT", zlib.compress(pixels, 6)) + _chunk(b"IEND", b""))


def _anchors(n):
    if type(n) is not int or n not in SIZES:
        raise ValueError("unsupported sequence length")
    positions = {1: "RED", 2: "BLUE", n - 1: "PURPLE", n: "YELLOW"}
    if n > 4:
        positions[n // 2] = "CYAN"
    return positions


@dataclass(frozen=True)
class Case:
    n: int
    change: str = "base"
    question: str = "edges"

    def __post_init__(self):
        marks = _anchors(self.n)
        if self.change not in ("base", *(str(i) for i in marks)):
            if self.change != "background" or self.n == 4:
                raise ValueError("unsupported change")
        if self.question in ("edges", "first_two"):
            return
        if self.change == "base":
            if self.question in ("X", "O") or (self.question == "full" and self.n <= 16):
                return
            if self.question in (f"index-{i}" for i in range(1, self.n + 1)):
                return
        raise ValueError("unsupported question")

    @property
    def colors(self):
        marks = _anchors(self.n)
        background = "ORANGE" if self.change == "background" else "GREEN"
        return tuple("ORANGE" if self.change == str(i) else marks.get(i, background)
                     for i in range(1, self.n + 1))

    @property
    def positions(self):
        if self.question == "edges":
            return (1, self.n)
        if self.question == "first_two":
            return (1, 2)
        if self.question == "full":
            return tuple(range(1, self.n + 1))
        if self.question in GLYPHS:
            return (self.n,)
        return (int(self.question.split("-")[1]),)

    @property
    def expected(self):
        if self.question in GLYPHS:
            return self.question
        colors = self.colors
        return ",".join(colors[i - 1] for i in self.positions)

    def images(self):
        for i, color in enumerate(self.colors, 1):
            glyph = self.question if i == self.n and self.question in GLYPHS else None
            yield _png(self.n, i, color, glyph)

    def image_hashes(self):
        """Ordered SHA-256 of source PNG bytes, distinct from engine render hashes."""
        return tuple(hashlib.sha256(img).hexdigest() for img in self.images())

    def request(self, model):
        if self.question in GLYPHS:
            prompt = "Какая латинская буква на последнем изображении? Верни только одну заглавную букву."
        else:
            target = {
                "edges": "первого и последнего изображений",
                "first_two": "первого и второго изображений",
                "full": "всех изображений по порядку",
            }.get(self.question, f"изображения номер {self.positions[0]} (счёт с единицы)")
            if len(self.positions) == 1:
                prompt = f"Назови основной цвет {target}. Ответь одним словом."
            else:
                prompt = (f"Назови основные цвета {target}. Число слов в ответе — "
                          f"{len(self.positions)}. Разделяй их запятой без пробелов.")
            prompt += f" Используй только {', '.join(RGB)}."
        parts = [{"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(img).decode("ascii")}}
            for img in self.images()]
        parts.append({"type": "text", "text": prompt})
        return dict(model=model, messages=[dict(role="user", content=parts)], stream=False,
                    temperature=0, seed=1214, max_tokens=192, chat_template_kwargs={"thinking": False})


def matrix(n):
    """One block. The core is the subset with question == 'edges'."""
    positions = sorted(_anchors(n))
    yield Case(n)
    for i in positions:
        yield Case(n, str(i))
    if n > 4:
        yield Case(n, "background")
    yield Case(n, question="first_two")
    if n <= 16:
        yield Case(n, question="full")
    for i in positions:
        yield Case(n, question=f"index-{i}")
    for glyph in GLYPHS:
        yield Case(n, question=glyph)


def check(case, response):
    """Strict score and bounded parsed answer. Never return unparsed model text."""
    choices = response.get("choices") if isinstance(response, dict) else None
    if not isinstance(choices, list) or len(choices) != 1 or response.get("error") is not None:
        raise ValueError("invalid completion")
    choice = choices[0]
    message = choice.get("message") if isinstance(choice, dict) else None
    if (not isinstance(message, dict) or choice.get("finish_reason") != "stop"
            or message.get("role") != "assistant" or message.get("tool_calls") not in (None, [])
            or message.get("function_call") is not None or message.get("refusal")
            or not isinstance(message.get("content"), str)):
        raise ValueError("incomplete or unexpected completion")
    answer = message["content"].strip()
    tokens = re.split(r"\s*,\s*", answer.upper())
    vocabulary = GLYPHS if case.question in GLYPHS else RGB
    valid = len(tokens) == len(case.positions) and all(t in vocabulary for t in tokens)
    parsed = ",".join(tokens) if valid else None
    return {"exact": answer == case.expected, "semantic": parsed == case.expected, "parsed": parsed}


def _input_sha256(request):
    inputs = {k: v for k, v in request.items() if k != "model"}
    canonical = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def probe(case, model, exchange, *, stack, caches, phase):
    """One call only. The adapter owns the run boundary and observes cache settings."""
    if stack not in ("A", "C") or not isinstance(model, str) or not model.strip():
        raise ValueError("invalid stack or model")
    if (type(caches) is not tuple or len(caches) != 2 or not all(type(v) is bool for v in caches)
            or phase not in ("first", "repeat")):
        raise ValueError("invalid cache plan")
    request = case.request(model)
    digest = _input_sha256(request)
    response, observed, prefix_tokens, mm_images = exchange(request, caches=caches, phase=phase)
    if (type(observed) is not tuple or not all(type(v) is bool for v in observed)
            or observed != caches):
        raise ValueError("cache settings not confirmed")
    for value, enabled in zip((prefix_tokens, mm_images), caches):
        if value is not None and (type(value) is not int or value < 0 or (value and not enabled)):
            raise ValueError("inconsistent cache counts")
    if mm_images is not None and mm_images > case.n:
        raise ValueError("invalid image count")
    return dict(stack=stack, n=case.n, change=case.change, question=case.question, phase=phase,
                input_sha256=digest, caches=caches, cached_tokens=prefix_tokens,
                cached_images=mm_images, **check(case, response))


def signatures(n, rows):
    """Compare complete edge blocks to predicted choices. An empty list means no fit."""
    cases = {c.change: c for c in matrix(n) if c.question == "edges"}
    answers = {}
    groups = set()
    for row in rows:
        key = row["change"]
        if row["n"] != n or row["question"] != "edges" or key in answers or key not in cases:
            raise ValueError("unexpected edge row")
        if row["input_sha256"] != _input_sha256(cases[key].request("fixture")):
            raise ValueError("unmatched input digest")
        groups.add((row["stack"], tuple(row["caches"]), row["phase"]))
        answers[key] = row["parsed"]
    if answers.keys() != cases.keys() or len(groups) != 1:
        raise ValueError("incomplete or mixed block")
    candidates = {"edges": n, "first_two": 2, "penultimate": n - 1}
    if n > 4:
        candidates["middle"] = n // 2
    matches = [label for label, pos in candidates.items() if all(
        answers[key] == f"{c.colors[0]},{c.colors[pos - 1]}" for key, c in cases.items())]
    if n > 4 and all(answers[key] == f"{c.colors[0]},{Counter(c.colors).most_common(1)[0][0]}"
                     for key, c in cases.items()):
        matches.append("plurality" if n == 8 else "majority")
    return matches


def verify_feature_positions(case, rendered, forwarded, *, prompt_tokens):
    """Check one complete uncached trace at the final embedding merge boundary.

    The caller independently binds both ordered lists to the same attempt.
    Compare digests of identical *representations* after the final cast.
    Partial traces (e.g. reused KV positions) cannot establish full alignment.
    """
    if (type(prompt_tokens) is not int or prompt_tokens <= 0
            or len(rendered) != case.n or len(forwarded) != case.n):
        raise ValueError("incomplete trace")
    previous_end = 0
    for digest, slot, item in zip(case.image_hashes(), rendered, forwarded, strict=True):
        if not isinstance(slot, dict) or not isinstance(item, dict):
            raise ValueError("invalid feature record")
        offset, length = slot.get("offset"), slot.get("length")
        if (type(offset) is not int or type(length) is not int or offset < previous_end
                or length < 1 or offset + length > prompt_tokens
                or slot.get("png_sha256") != digest or item.get("png_sha256") != digest
                or type(item.get("offset")) is not int or type(item.get("length")) is not int
                or item["offset"] != offset or item["length"] != length):
            raise ValueError("image or position mismatch")
        aligned = item.get("aligned_sha256")
        if (not isinstance(aligned, str) or not re.fullmatch("[0-9a-f]{64}", aligned)
                or item.get("input_sha256") != aligned):
            raise ValueError("unverified feature slice")
        previous_end = offset + length
    return case.n
