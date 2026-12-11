"""Bounded JSON and server-sent-event transport for registered chatbot APIs."""
import json
import re
import time

MAX_BYTES = 262144
FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}|\d{1,3}")
HEADER = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,63}")
ENV = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")
FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "content-type", "accept"}


def field_path(value, *, writing=False, optional=False):
    if value == "" and optional:
        return ()
    parts = value.split(".") if isinstance(value, str) else []
    if not 1 <= len(parts) <= 8 or not all(
        FIELD.fullmatch(x) and (not writing or not x.isdecimal()) for x in parts
    ):
        raise ValueError("Đường dẫn ánh xạ JSON không hợp lệ.")
    return tuple(parts)


def field_value(obj, path, fallback=None):
    for key in path:
        if isinstance(obj, dict) and key in obj:
            obj = obj[key]
        elif isinstance(obj, list) and key.isdecimal() and int(key) < len(obj):
            obj = obj[int(key)]
        else:
            return fallback
    return obj


def set_field(obj, path, value):
    for key in path[:-1]:
        obj = obj.setdefault(key, {})
    obj[path[-1]] = value


def read_stream(response, text_path, done_path, checkpoint):
    parts, data, total, size = [], [], 0, 0
    complete, truncated = False, False
    deadline = time.monotonic() + 40
    while total <= MAX_BYTES:
        checkpoint()
        if time.monotonic() > deadline:
            raise TimeoutError
        raw = response.readline(min(65537, MAX_BYTES + 1 - total))
        total += len(raw)
        if total > MAX_BYTES or len(raw) > 65536:
            raise ValueError("SSE exceeds size limit")
        if raw and not raw.endswith((b"\n", b"\r")):
            raise ValueError("SSE line incomplete")
        if not raw:
            break
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            chunk = "\n".join(data)
            data.clear()
            if chunk == "[DONE]":
                complete = True
                break
            obj = json.loads(chunk)
            text = field_value(obj, text_path)
            if text is not None:
                if not isinstance(text, str):
                    raise ValueError("SSE text must be a string")
                size += len(text)
                if size > 16384:
                    raise ValueError("SSE text exceeds limit")
                parts.append(text)
            done = field_value(obj, done_path) if done_path else None
            if done is True or isinstance(done, str) and done:
                complete, truncated = True, done not in (True, "stop")
                break
    return "".join(parts), not complete or truncated
