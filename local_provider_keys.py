"""Manage model-provider credentials for the local settings page."""

from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock


KEY_FILE = Path(__file__).resolve().with_name("api_keys.local.json")
PROVIDERS = {
    "gemini": ("GEMINI_API_KEY", "generativelanguage.googleapis.com", "/v1beta/models?pageSize=1"),
    "groq": ("GROQ_API_KEY", "api.groq.com", "/openai/v1/models"),
}
KEY_PATTERN = re.compile(r"[!-~]{1,512}")
LOCK = Lock()


def read_keys():
    try:
        with KEY_FILE.open("rb") as stream:
            raw = stream.read(8193)
        if len(raw) > 8192:
            raise ValueError
        data = json.loads(raw.decode("utf-8-sig"))
        names = {details[0] for details in PROVIDERS.values()}
        if not isinstance(data, dict) or data.keys() - names:
            raise ValueError
        if not all(isinstance(value, str) and (not value.strip() or KEY_PATTERN.fullmatch(value.strip()))
                   for value in data.values()):
            raise ValueError
        return {name: value.strip() for name, value in data.items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        raise ValueError("Không đọc được api_keys.local.json. Kiểm tra định dạng tệp.") from None


def key_status():
    local = read_keys()
    return {
        provider: {"local": bool(local.get(name)), "environment": bool(environment_key(name))}
        for provider, (name, _, _) in PROVIDERS.items()
    }


def environment_key(name):
    value = os.getenv(name, "").strip()
    return value if KEY_PATTERN.fullmatch(value) else ""


def write_keys(keys):
    payload = (json.dumps(keys, indent=2) + "\n").encode("utf-8")
    try:
        with NamedTemporaryFile(dir=KEY_FILE.parent, prefix="api_keys.local.",
                                suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            except OSError:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, KEY_FILE)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError:
        raise ValueError("Không lưu được cấu hình khóa cục bộ.") from None


def check_connection(provider, host, path, key):
    if not key:
        raise ValueError("Chưa có khóa để kiểm tra.")
    headers = {"x-goog-api-key": key} if provider == "gemini" else {"Authorization": "Bearer " + key}
    connection = HTTPSConnection(host, timeout=8)
    try:
        connection.request("GET", path, headers=headers)
        status = connection.getresponse().status
    except (OSError, HTTPException):
        raise ValueError("Không kết nối được với nhà cung cấp mô hình.") from None
    finally:
        connection.close()
    if status != 200:
        raise ValueError(f"Nhà cung cấp trả HTTP {status}. Kiểm tra khóa và quyền truy cập.")


def apply_action(data):
    provider = data.get("provider")
    action = data.get("action")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("Nhà cung cấp không hợp lệ.")
    name, host, path = PROVIDERS[provider]
    fields = {"provider", "action"}
    if action == "check" and set(data) == fields:
        key = environment_key(name) or read_keys().get(name, "")
        check_connection(provider, host, path, key)
        return key_status()
    if action == "save" and set(data) == fields | {"key"}:
        value = data["key"]
        if not isinstance(value, str) or not KEY_PATTERN.fullmatch(value.strip()):
            raise ValueError("Khóa phải có từ 1 đến 512 ký tự và không chứa khoảng trắng.")
        with LOCK:
            local = read_keys()
            local[name] = value.strip()
            write_keys(local)
    elif action == "delete" and set(data) == fields:
        with LOCK:
            local = read_keys()
            if name in local:
                del local[name]
                write_keys(local)
    else:
        raise ValueError("Thao tác không hợp lệ.")
    return key_status()
