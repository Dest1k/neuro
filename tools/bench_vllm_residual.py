#!/usr/bin/env python3
"""Measure a single synthetic streaming chat request to a local vLLM endpoint.

Times are host-local perf_counter_ns values. TTFT uses the first nonempty
reasoning/content event. Chunk gaps are observable at the client. Token ITL
is only an estimate based on usage.completion_tokens and the first-to-last
chunk span. No text, credentials, history or provider diagnostics are returned.
"""

import argparse
from contextlib import closing, nullcontext
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit


MAX_BYTES = 4 * 1024 * 1024
MAX_EVENT = 64 * 1024
LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))


class _Failure(Exception):
    """Only internal, fixed error codes may cross the reporting boundary."""


def _endpoint(url, api_key, allow_remote, allow_plaintext):
    if (not isinstance(url, str) or not re.fullmatch(r"[!-~]{1,2048}", url)
            or any(c in url for c in r"\?#@%")):
        raise ValueError
    parsed = urlsplit(url)
    host = parsed.hostname
    if not host or parsed.scheme not in ("http", "https"):
        raise ValueError
    tls = parsed.scheme == "https"
    address = ipaddress.ip_address("127.0.0.1" if host == "localhost" else host)
    if address.version == 6 and address.ipv4_mapped is not None:
        raise ValueError
    authority = f"[{host}]" if address.version == 6 else host
    if parsed.port is not None:
        authority += f":{parsed.port}"
    if parsed.netloc.lower() != authority or parsed.port == 0:
        raise ValueError
    if not address.is_loopback:
        if allow_remote is not True or not any(address in net for net in LAN):
            raise ValueError
        if api_key is not None and not tls and allow_plaintext is not True:
            raise ValueError
    if api_key is not None and (not isinstance(api_key, str) or not re.fullmatch(r"[!-~]{1,4096}", api_key)):
        raise ValueError
    path = parsed.path.removesuffix("/")
    if not path or path.endswith("/v1"):
        path = (path or "/v1") + "/chat/completions"
    if not re.fullmatch(r"(?:/[\w-]+)*/v1/chat/completions", path):
        raise ValueError
    return host, address, parsed.port or (443 if tls else 80), tls, authority, path


def _request(model, max_tokens, prompt_id, *, json_id=None):
    if (not isinstance(model, str) or not 1 <= len(model) <= 512 or not model.isprintable()
            or not model.strip() or type(max_tokens) is not int or not 1 <= max_tokens <= 2048
            or type(prompt_id) is not int or not 0 <= prompt_id < 2**31):
        raise ValueError
    prompt = (f"Starting at {prompt_id:010d}, list 2048 consecutive integers in ascending order. "
              "Separate them with spaces. Output only the numbers.")
    request = dict(model=model, messages=[dict(role="user", content=prompt)],
                   temperature=0, max_tokens=max_tokens, stream=True,
                   stream_options=dict(include_usage=True))
    if json_id is not None:
        request["request_id"] = json_id
    return json.dumps(request).encode("ascii")


def _events(response, deadline):
    """Yield complete SSE data events. Bound the total transfer and each event."""
    size = event_size = 0
    data = []
    while True:
        line = response.readline(MAX_EVENT + 1)
        stamp = time.perf_counter_ns()
        if stamp >= deadline:
            raise TimeoutError
        if not line:
            raise _Failure("truncated")
        size += len(line)
        event_size += len(line)
        if size > MAX_BYTES or event_size > MAX_EVENT:
            raise _Failure("too_large")
        if not line.endswith(b"\n"):
            raise _Failure("truncated")
        line = line.rstrip(b"\r\n")
        if not line:
            if data:
                yield b"\n".join(data), stamp
            event_size = 0
            data.clear()
        elif line.startswith(b"data:"):
            data.append(line[5:].removeprefix(b" "))
        elif line.startswith(b"event:") and line[6:].strip() == b"error":
            raise _Failure("api_error")


def _unique_fields(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise _Failure("bad_stream")
    return row


def _consume(response, deadline, result, stamps, max_tokens, first_token_event):
    correlated = "request_id" in result
    for payload, stamp in _events(response, deadline):
        if payload.strip() == b"[DONE]":
            result["done_ns"] = stamp
            if not stamps:
                raise _Failure("no_output")
            if not result["completion_tokens"]:
                raise _Failure("missing_usage")
            if correlated and result["finish_reason"] is None:
                raise _Failure("missing_finish")
            return
        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_fields if correlated else None)
        if not isinstance(obj, dict):
            raise _Failure("bad_stream")
        if obj.get("error") is not None:
            raise _Failure("api_error")
        # Check each frame before recording usage or signalling first output.
        if (result.get("request_id_mode") == "json_sse"
                and obj.get("id") != "chatcmpl-" + result["request_id"]):
            raise _Failure("response_id_mismatch")
        usage = obj.get("usage")
        if usage is not None:
            if correlated and result["completion_tokens"] is not None:
                raise _Failure("duplicate_usage")
            if not isinstance(usage, dict):
                raise _Failure("bad_usage")
            count = usage.get("completion_tokens")
            if type(count) is not int or not 0 <= count <= max_tokens:
                raise _Failure("bad_usage")
            result["completion_tokens"] = count
            prompt = usage.get("prompt_tokens")
            if type(prompt) is int and 0 <= prompt <= 2**31:
                result["prompt_tokens"] = prompt

        choices = obj.get("choices", [])
        if not isinstance(choices, list) or len(choices) > 1:
            raise _Failure("bad_stream")
        if not choices:
            if usage is None:
                raise _Failure("bad_stream")
            continue
        choice = choices[0]
        if not isinstance(choice, dict) or (correlated and type(choice.get("index", 0)) is not int):
            raise _Failure("bad_stream")
        if correlated and result["finish_reason"] is not None:
            raise _Failure("choice_after_finish")
        if choice.get("index", 0) != 0:
            raise _Failure("bad_stream")
        finish = choice.get("finish_reason")
        if finish is not None:
            if finish not in ("stop", "length"):
                raise _Failure("unexpected_finish")
            result["finish_reason"] = finish
        if correlated and result["completion_tokens"] is not None and usage is None:
            raise _Failure("choice_after_usage")
        delta = choice.get("delta", {})
        if not isinstance(delta, dict):
            raise _Failure("bad_stream")
        if any(delta.get(k) is not None and not isinstance(delta[k], str)
               for k in ("content", "reasoning", "reasoning_content")):
            raise _Failure("bad_stream")
        reasoning = delta.get("reasoning") or delta.get("reasoning_content")
        content = delta.get("content")
        # A leading whitespace-only frame does not establish progress on the
        # prompt. Keep later whitespace in the actual SSE gap series.
        if (reasoning or content) and (stamps or (reasoning or "").strip() or (content or "").strip()):
            stamps.append(stamp)
            if len(stamps) == 1 and first_token_event is not None:
                first_token_event.set()
            for name, value in (("reasoning", reasoning), ("content", content)):
                if value:
                    result[name + "_chunks"] += 1
                    if result[name + "_first_ns"] is None:
                        result[name + "_first_ns"] = stamp


class _BorrowedReader:
    """Let HTTPResponse finish a framed body without discarding buffered bytes."""
    def __init__(self, reader):
        self._reader = reader

    def __getattr__(self, name):
        return getattr(self._reader, name)

    def close(self):
        pass  # The caller owns the reader through the EOF check.


def _exchange(endpoint, api_key, body, deadline, result, stamps, max_tokens, wait_eof, first_token_event):
    host, address, port, tls, authority, path = endpoint

    def remaining():
        interval = (deadline - time.perf_counter_ns()) / 1e9
        if interval <= 0:
            raise TimeoutError
        return interval

    headers = {"Host": authority, "Content-Type": "application/json", "Accept": "text/event-stream",
               "Connection": "close", "Accept-Encoding": "identity"}
    if "request_id" in result:
        headers["X-Request-Id"] = result["request_id"]
    if api_key is not None:
        headers["Authorization"] = "Bearer " + api_key

    # Numeric TCP connection only. No proxy lookup, DNS, auto-reconnect or redirect handling.
    with closing(http.client.HTTPConnection(host, port)) as conn:
        conn.auto_open = False
        conn.set_debuglevel(0)
        family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        conn.sock = socket.socket(family, socket.SOCK_STREAM)
        conn.sock.settimeout(remaining())
        conn.sock.connect((str(address), port))
        if tls:
            context = ssl.create_default_context()
            conn.sock.settimeout(remaining())
            conn.sock = context.wrap_socket(conn.sock, server_hostname=host)
        sock = conn.sock
        sock.settimeout(remaining())

        # Force an absolute deadline even if each individual recv makes progress.
        def interrupt():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(remaining(), interrupt)
        timer.start()
        try:
            result["post_begin_ns"] = time.perf_counter_ns()
            conn.request("POST", path, body=body, headers=headers)
            result["post_return_ns"] = time.perf_counter_ns()
            # The HTTP reader may already hold bytes past Content-Length or
            # the last chunk. Check EOF on that same reader before closing it.
            response = conn.getresponse()
            with (closing(response.fp) if wait_eof else nullcontext()) as eof, response:
                if eof is not None:
                    response.fp = _BorrowedReader(eof)
                result["http_status"] = response.status
                if response.status != 200:
                    raise _Failure("http_error")
                if "request_id" in result:
                    echo = response.headers.get_all("X-Request-Id")
                    optional = result.get("request_id_mode") == "json_sse" and echo is None
                    if not optional and echo != [result["request_id"]]:
                        raise _Failure("request_id_mismatch")
                length = response.getheader("Content-Length")
                transfer = response.getheader("Transfer-Encoding", "").lower()
                if (response.getheader("Content-Type", "").partition(";")[0].strip().lower() != "text/event-stream"
                        or response.getheader("Content-Encoding", "identity").lower() != "identity"
                        or transfer not in ("", "chunked")
                        or length is not None and (transfer or not length.isdecimal() or int(length) > MAX_BYTES)):
                    raise _Failure("bad_headers")
                _consume(response, deadline, result, stamps, max_tokens, first_token_event)
                # DONE ends the sample, not the HTTP transfer. Closing at that
                # marker can race the proxy before it reads the last chunk.
                trailer = response.read(1025)
                if time.perf_counter_ns() >= deadline:
                    raise TimeoutError
                if len(trailer) > 1024 or trailer.strip() or response.length:
                    raise _Failure("bad_trailer")
                if eof is not None and eof.read(1):
                    raise _Failure("bad_trailer")
                remaining()
        finally:
            timer.cancel()
            timer.join()


def _summary(gaps):
    if not gaps:
        return None
    values = sorted(gaps)

    def percentile(q):
        pos = (len(values) - 1) * q / 100
        return values[int(pos)] + (pos % 1) * (values[math.ceil(pos)] - values[int(pos)])

    return dict(n=len(values), mean=sum(values) / len(values), p50=percentile(50),
                p95=percentile(95), p99=percentile(99), maximum=values[-1])


def _valid_request_id(value):
    return (type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None
            and value != "0" * 32)


def request_binding(calls):
    """Classify a capture prefix, including warm-up and post-check attempts."""
    rows = [row for call in calls for row in call["batch"]]
    if not any("request_id" in row or "request_id_confirmed" in row
               or "request_id_mode" in row for row in rows):
        return "untracked"
    mode = rows[0].get("request_id_mode", "header")
    if mode not in ("header", "json_sse"):
        return "invalid"
    seen = set()
    for row in rows:
        key = row.get("request_id")
        if (row.get("request_id_mode", "header") != mode or not _valid_request_id(key)
                or key in seen or row.get("request_id_confirmed") is not True
                or type(row.get("http_status")) is not int or row["http_status"] != 200
                or row.get("finish_reason") not in ("stop", "length")
                or row.get("ok") is not True or row.get("error") is not None):
            return "invalid"
        seen.add(key)
    return "client_echo"


def run_once(url, model, *, api_key=None, max_tokens=64, timeout=30, prompt_id=0,
             allow_remote=False, allow_plaintext=False, wait_eof=False, first_token_event=None,
             request_id=None, request_id_mode="header"):
    """Return one JSON-safe timing record. Only synthetic input is accepted.

    A fresh optional threading.Event signals the first nonempty reasoning
    or content chunk. It never signals a role, heartbeat or usage record.
    Pass a key explicitly here or use --key-env in the CLI. A remote LAN host
    requires allow_remote. Sending a key over HTTP on LAN additionally requires
    allow_plaintext. Failures never retry and carry no provider message.

    A fresh, opaque request_id from the trial plan requires a terminal choice,
    usage, DONE and EOF. Header mode requires exactly one matching response
    header. Explicit json_sse also sends the ID in JSON for gateways that
    rebuild headers. It requires chatcmpl-<ID> on every JSON event including
    usage and rejects conflicting or duplicate headers. No fallback or retry.
    An echo alone cannot link a request to an engine or prove token times.
    """
    stamps = []
    result = dict(ok=False, error=None, http_status=None, finish_reason=None,
                  completion_tokens=None, prompt_tokens=None, reasoning_chunks=0, content_chunks=0,
                  reasoning_first_ns=None, content_first_ns=None, done_ns=None, ttft_ms=None,
                  itl_est_ms=None, decode_tok_s=None, total_tok_s=None,
                  post_begin_ns=None, post_return_ns=None)
    try:
        if first_token_event is not None and (not isinstance(first_token_event, threading.Event)
                                              or first_token_event.is_set()):
            raise ValueError
        if type(timeout) not in (int, float) or not 0 < timeout <= 120:
            raise ValueError
        endpoint = _endpoint(url, api_key, allow_remote, allow_plaintext)
        if request_id_mode not in ("header", "json_sse") or (
                request_id_mode == "json_sse" and request_id is None):
            raise ValueError
        if request_id is not None and (not _valid_request_id(request_id) or request_id == api_key):
            raise ValueError
        body = _request(model, max_tokens, prompt_id,
                        json_id=request_id if request_id_mode == "json_sse" else None)
        if request_id is not None:
            result.update(request_id=request_id, request_id_confirmed=False)
            if request_id_mode == "json_sse":
                result["request_id_mode"] = request_id_mode
            wait_eof = True
    except (ValueError, TypeError, OverflowError):
        return dict(result, error="invalid_config", start_ns=None, first_ns=None, last_ns=None,
                    elapsed_ms=None, chunks=0, chunk_gap_ms=None)
    start = time.perf_counter_ns()
    deadline = start + int(timeout * 1e9)
    try:
        _exchange(endpoint, api_key, body, deadline, result, stamps, max_tokens, wait_eof, first_token_event)
        result["ok"] = True
    except _Failure as exc:
        result["error"] = str(exc)
    except TimeoutError:
        result["error"] = "timeout"
    except (http.client.HTTPException, OSError):
        result["error"] = "transport"
    except (ValueError, OverflowError, RecursionError):
        result["error"] = "bad_stream"

    done = result["done_ns"] if result["done_ns"] is not None else time.perf_counter_ns()
    if done >= deadline:
        result.update(ok=False, error="timeout")
    first = stamps[0] if stamps else None
    last = stamps[-1] if stamps else None
    gaps = [(b - a) / 1e6 for a, b in zip(stamps, stamps[1:])]
    result.update(start_ns=start, first_ns=first, last_ns=last, done_ns=done,
                  elapsed_ms=(done - start) / 1e6, chunks=len(stamps), chunk_ns=list(stamps),
                  chunk_gap_ms=_summary(gaps))
    if first is not None:
        result["ttft_ms"] = (first - start) / 1e6
    if result["ok"]:
        if request_id is not None:
            result["request_id_confirmed"] = True
        tokens = result["completion_tokens"]
        if done > start:
            result["total_tok_s"] = tokens * 1e9 / (done - start)
        if tokens > 1 and last > first:
            result["itl_est_ms"] = (last - first) / 1e6 / (tokens - 1)
            result["decode_tok_s"] = (tokens - 1) * 1e9 / (last - first)
    return result


def summarize_overlap(timing, samples, devices, *, macs_per_tile=8 * 16 * 4096):
    """Compare local tile counters over the first-to-last nonempty SSE window.

    All timestamps must use the same host's perf_counter_ns clock. Rows are
    (timestamp_ns, device, cumulative_tiles, duty_permille) in observation
    order per device. No sorting, extrapolation or use of exterior samples.
    Active/zero fractions are the shares of observed time in intervals with
    positive/zero tile deltas, not GPU utilization. Duty fractions are sample
    counts. A gap over 200 ms, including either uncovered edge, is stale.
    Group TH/s sums independently observed device rates only if all are valid.
    """
    if type(macs_per_tile) is not int or macs_per_tile <= 0:
        raise ValueError("invalid MAC count per tile")
    if (not devices or any(type(d) is not int or d < 0 for d in devices)
            or len(set(devices)) != len(devices)):
        raise ValueError("expected distinct nonnegative device ordinals")
    result = dict(ok=False, error=None, window_ns=None, th_s=None, active_devices=None,
                  stale=False, per_device={})
    first, last = timing.get("first_ns"), timing.get("last_ns")
    if timing.get("ok", True) is not True:
        return dict(result, error="failed_request")
    if type(first) is not int or type(last) is not int or not 0 <= first < last < 2**64:
        return dict(result, error="invalid_window")
    result["window_ns"] = last - first
    grouped = {d: [] for d in devices}
    for stamp, device, tiles, duty in samples:
        if type(device) is not int or type(stamp) is not int:
            raise ValueError("expected integer device and timestamp")
        if device in grouped and first <= stamp <= last:
            grouped[device].append((stamp, tiles, duty))

    for device, rows in grouped.items():
        item = dict(ok=False, error=None, samples=len(rows), stale=False, first_ns=None,
                    last_ns=None, elapsed_ns=None, coverage=None, max_gap_ns=None,
                    delta_tiles=None, th_s=None, active_fraction=None, zero_fraction=None,
                    duty_zero_fraction=None, duty_lost_fraction=None, duty_ungated_fraction=None)
        result["per_device"][str(device)] = item
        if len(rows) < 2:
            item["error"] = "insufficient_samples"
            continue
        if any(type(n) is not int or not 0 <= n < 2**64 or type(d) is not int
               or not -2 <= d <= 1000 for _, n, d in rows):
            item["error"] = "invalid_sample"
            continue
        steps = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(rows, rows[1:])]
        if any(dt <= 0 for dt, _ in steps):
            item["error"] = "nonmonotonic_clock"
            continue
        if any(dn < 0 for _, dn in steps):
            item["error"] = "counter_reset"
            continue
        start, end = rows[0][0], rows[-1][0]
        elapsed, delta = end - start, rows[-1][1] - rows[0][1]
        gap = max(start - first, last - end, max(dt for dt, _ in steps))
        item.update(first_ns=start, last_ns=end, elapsed_ns=elapsed, max_gap_ns=gap,
                    coverage=elapsed / (last - first), delta_tiles=delta,
                    duty_zero_fraction=sum(d == 0 for _, _, d in rows) / len(rows),
                    duty_lost_fraction=sum(d == -1 for _, _, d in rows) / len(rows),
                    duty_ungated_fraction=sum(d == -2 for _, _, d in rows) / len(rows))
        if gap > 200_000_000:
            item.update(error="stale", stale=True)
            result["stale"] = True
            continue
        active = sum(dt for dt, dn in steps if dn > 0)
        item.update(ok=True, th_s=delta * macs_per_tile / (elapsed * 1000),
                    active_fraction=active / elapsed, zero_fraction=(elapsed - active) / elapsed)

    values = result["per_device"].values()
    if all(v["ok"] for v in values):
        result.update(ok=True, th_s=sum(v["th_s"] for v in values),
                      active_devices=sum(v["delta_tiles"] > 0 for v in values))
    else:
        result["error"] = "incomplete_group"
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. See --help. Use --key-env for authentication.\n")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--url", required=True, help="http(s)://IP:port/v1 or full chat/completions endpoint")
    parser.add_argument("--model", required=True)
    parser.add_argument("--key-env", help="name of an environment variable containing a bearer token")
    parser.add_argument("--allow-remote", action="store_true", help="allow a private LAN IP")
    parser.add_argument("--wait-eof", action="store_true", help="wait for a closing proxy to finish the upstream stream")
    parser.add_argument("--allow-plaintext", action="store_true", help="allow bearer on cleartext HTTP over LAN")
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=30, help="whole request deadline in seconds, up to 120")
    parser.add_argument("--prompt-id", type=int, default=0, help="vary synthetic input across calls")
    parser.add_argument("--request-id", help="fresh 32-digit lowercase hex ID from the trial plan")
    parser.add_argument("--request-id-mode", choices=("header", "json_sse"), default="header",
                        help="require response header echo or vLLM chat ID in every SSE JSON event")
    args = vars(parser.parse_args(argv))
    name = args.pop("key_env")
    if name is not None:
        if not re.fullmatch(r"[a-zA-Z_]\w{0,127}", name) or not os.environ.get(name):
            parser.error("missing key")
        args["api_key"] = os.environ[name]
    result = run_once(**args)
    print(json.dumps(result, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
