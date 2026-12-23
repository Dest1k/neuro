"""Compute exact decode rate after verified group delivery."""

from fractions import Fraction


def decode_rate(usage, delta):
    """Return post-first tokens per summed request decode second.

    Usage is a list of [prompt, completion] counts after verified delivery.
    Never substitute SSE fragment counts or interpret this as wall throughput.
    """
    if type(usage) is not list or not 1 <= len(usage) <= 8:
        raise ValueError("usage must be a list of 1..8 pairs")

    prompt_sum = 0
    completion_sum = 0
    for pair in usage:
        if type(pair) is not list or len(pair) != 2:
            raise ValueError("each usage entry must be a [prompt, completion] pair")
        prompt, completion = pair
        if (type(prompt) is not int or prompt <= 0
                or type(completion) is not int or completion <= 0):
            raise ValueError("usage tokens must be positive exact ints")
        prompt_sum += prompt
        completion_sum += completion

    required = (
        "prompt_tokens_total", "generation_tokens_total",
        "request_generation_tokens_sum", "request_generation_tokens_count",
        "request_decode_time_seconds_count", "num_preemptions_total",
        "request_decode_time_seconds_sum",
    )
    if type(delta) is not dict or any(key not in delta for key in required):
        raise ValueError("delta must contain all required fields")

    allowed = "0123456789+-.eE"

    def number(text):
        if type(text) is not str or not text or any(char not in allowed for char in text):
            raise ValueError("delta values must be finite non-negative decimal strings")
        try:
            value = Fraction(text)
        except (ValueError, ZeroDivisionError):
            raise ValueError("invalid decimal delta") from None
        if value < 0:
            raise ValueError("negative delta")
        return value

    prompt_total = number(delta["prompt_tokens_total"])
    generation_total = number(delta["generation_tokens_total"])
    generation_sum = number(delta["request_generation_tokens_sum"])
    generation_count = number(delta["request_generation_tokens_count"])
    decode_time_count = number(delta["request_decode_time_seconds_count"])
    preemptions = number(delta["num_preemptions_total"])
    decode_seconds = number(delta["request_decode_time_seconds_sum"])

    requests = len(usage)
    if prompt_total != prompt_sum:
        raise ValueError("prompt token total mismatch")
    if generation_total != completion_sum or generation_sum != completion_sum:
        raise ValueError("generation token total mismatch")
    if generation_count != requests or decode_time_count != requests:
        raise ValueError("request count mismatch")
    if preemptions != 0:
        raise ValueError("preemptions must be zero")

    numerator = completion_sum - requests
    if numerator == 0 and decode_seconds == 0:
        return None
    if numerator == 0 or decode_seconds == 0:
        raise ValueError("only one of decode numerator and time is zero")
    return Fraction(numerator, 1) / decode_seconds
