# SPDX-License-Identifier: MIT
"""Compile a private paired request client offline. No sockets or deployment."""
from hashlib import sha256

CLIENT = "a3f8dd922591197cfc21be50aee9bf1cb31460cecab220edf827a6c52b2ae08e"


def _once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("unexpected client source")
    return source.replace(old, new)


_SAMPLE = '''        if choices:
            count = None
            if usage is not None:
                _check(type(usage) is dict, "bad_progress")
                prompt, count, total = (usage.get(k) for k in
                                        ("prompt_tokens", "completion_tokens", "total_tokens"))
                _check(type(prompt) is type(count) is type(total) is int and prompt == 371
                       and previous <= count <= max_tokens and total == prompt + count,
                       "bad_progress")
                previous = count
            samples.append([stamp, count])
        else:
            _check(choices == [] and "choices" in obj, "missing_final_choices")
            _check(type(usage) is dict and "finish_reason" in result, "bad_usage")'''


def adapt(original: bytes) -> bytes:
    """Keep the original request binding, stream correlation, digest and EOF checks."""
    if type(original) is not bytes or sha256(original).hexdigest() != CLIENT:
        raise ValueError("expected the common A42/B48 client")
    src = original.decode()
    src = _once(src, 'or {}, include_usage=True)',
                'or {}, include_usage=True, continuous_usage_stats=True)')
    for reason in ("not_prepared", "request_profile"):
        src = _once(src, f'obj.get("stream_options", {{}}).get("include_usage") is True, "{reason}")',
                    'obj.get("stream_options", {}).get("include_usage") is True\n'
                    f'           and obj["stream_options"].get("continuous_usage_stats") is True, "{reason}")')
    src = _once(src, '    stamps = result["chunk_ns"]',
                '    stamps = result["chunk_ns"]\n    samples = []\n    previous = 0')
    src = _once(src, '        if usage is not None:\n'
                '            _check(type(usage) is dict and "finish_reason" in result, "bad_usage")',
                _SAMPLE)
    # The terminal usage row has no choice. Never use its timestamp as progress.
    src = _once(src, '    extra = dict(profile_sha256=INPUT_SHA256,',
                '    extra = dict(usage_samples=samples, profile_sha256=INPUT_SHA256,')
    compile(src, "client.py", "exec", dont_inherit=True)
    return src.encode()
