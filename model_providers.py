"""Model selection and HTTPS adapters for the web application."""
import http.client
from job_control import checkpoint
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from lab_engine import MAX_RESPONSE, Ollama, OllamaError
from targets import cloud_provider

CLOUD_MODELS = {
    "gemini": ("GEMINI_API_KEY", "gemini-2.5-flash", "generativelanguage.googleapis.com"),
    "groq": ("GROQ_API_KEY", "openai/gpt-oss-20b", "api.groq.com"),
}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,100}")


API_KEY_FILE = Path(__file__).resolve().with_name("api_keys.local.json")


class ApiKeyConfigError(ValueError):
    """Local key configuration cannot be loaded."""


def read_local_keys():
    try:
        with API_KEY_FILE.open("rb") as stream:
            payload = stream.read(8193)
        if len(payload) > 8192:
            raise ValueError
        data = json.loads(payload.decode("utf-8-sig"))
        supported = {config[0] for config in CLOUD_MODELS.values()}
        if not isinstance(data, dict) or data.keys() - supported:
            raise ValueError
        keys = {}
        for name, value in data.items():
            if not isinstance(value, str) or any(not 33 <= ord(char) <= 126 for char in value.strip()):
                raise ValueError
            keys[name] = value.strip()
        return keys
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        raise ApiKeyConfigError(
            "Không đọc được api_keys.local.json. Kiểm tra cú pháp và định dạng theo api_keys.example.json."
        ) from None


class ModelProviders:
    supports_output_schema = True

    def __init__(self, ollama, timeout):
        self.ollama = ollama
        self.timeout = timeout
        self.hosted = {}
        local_keys = read_local_keys()
        for provider, (key_var, default_model, _) in CLOUD_MODELS.items():
            key = os.environ.get(key_var, "").strip() or local_keys.get(key_var, "")
            model = os.environ.get(f"KMA_LAB_{provider.upper()}_MODEL", "").strip() or default_model
            if not MODEL_ID.fullmatch(model) or any(p in (".", "..", "") for p in model.split("/")):
                raise ValueError(f"Tên model {provider} không hợp lệ.")
            if key and all(33 <= ord(char) <= 126 for char in key):
                self.hosted[f"{provider}:{model}"] = (provider, model, key)

        self.compat = None
        endpoint = os.environ.get("KMA_LAB_OPENAI_COMPAT_ENDPOINT", "").strip()
        if endpoint:
            url = urlsplit(endpoint)
            model = os.environ.get("KMA_LAB_OPENAI_COMPAT_MODEL", "").strip()
            key = os.environ.get("KMA_LAB_OPENAI_COMPAT_API_KEY", "").strip()
            if (not url.hostname or url.username is not None or url.query or url.fragment or url.port == 0
                    or not url.path.endswith("/chat/completions") or url.path.startswith("//")
                    or any(not 33 <= ord(c) <= 126 or c == chr(92) for c in endpoint)
                    or (url.scheme != "https" and not (url.scheme == "http" and url.hostname == "127.0.0.1"))
                    or not MODEL_ID.fullmatch(model) or any(not 33 <= ord(c) <= 126 for c in key)):
                raise ValueError("Kiểm tra endpoint, model và API key của OpenAI-compatible.")
            self.compat = url
            self.hosted[f"openai_compat:{model}"] = ("openai_compat", model, key)

    def key_status(self):
        local = read_local_keys()
        return {
            provider: {"local": bool(local.get(name)), "environment": bool(os.getenv(name, "").strip())}
            for provider, (name, _, _) in CLOUD_MODELS.items()
        }

    def edit_key(self, data):
        provider = data.get("provider")
        if not isinstance(provider, str) or provider not in CLOUD_MODELS:
            raise ValueError("Nhà cung cấp không hợp lệ.")
        name, default_model, _ = CLOUD_MODELS[provider]
        keys = read_local_keys()
        if data.get("action") == "delete" and set(data) == {"provider", "action"}:
            keys.pop(name, None)
        elif data.get("action") == "save" and set(data) == {"provider", "action", "key"}:
            key = data["key"]
            if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,512}", key):
                raise ValueError("Khóa phải có từ 1 đến 512 ký tự và không chứa khoảng trắng.")
            keys[name] = key
        else:
            raise ValueError("Thao tác không hợp lệ.")

        payload = json.dumps(keys, indent=2).encode() + b"\n"
        if len(payload) > 8192:
            raise ValueError("Cấu hình vượt giới hạn kích thước.")
        with tempfile.NamedTemporaryFile(
            dir=API_KEY_FILE.parent, prefix="api_keys.local.", suffix=".tmp", delete=False
        ) as temp:
            path = Path(temp.name)
            try:
                temp.write(payload)
                temp.flush()
                os.fsync(temp.fileno())
            except OSError:
                temp.close()
                path.unlink(missing_ok=True)
                raise
        try:
            os.replace(path, API_KEY_FILE)
        finally:
            path.unlink(missing_ok=True)

        model = os.getenv(f"KMA_LAB_{provider.upper()}_MODEL", "").strip() or default_model
        effective = os.getenv(name, "").strip() or keys.get(name, "")
        hosted = self.hosted.copy()
        if effective:
            hosted[f"{provider}:{model}"] = (provider, model, effective)
        else:
            hosted.pop(f"{provider}:{model}", None)
        self.hosted = hosted

    def check_key(self, provider):
        if not isinstance(provider, str) or provider not in CLOUD_MODELS:
            raise ValueError("Nhà cung cấp không hợp lệ.")
        record = next((r for r in self.hosted.values() if r[0] == provider), None)
        if record is None:
            raise ValueError("Chưa có khóa để kiểm tra.")
        if provider == "gemini":
            endpoint, headers = "/v1beta/models?pageSize=1", {"x-goog-api-key": record[2]}
        else:
            endpoint, headers = "/openai/v1/models", {"Authorization": "Bearer " + record[2]}
        connection = http.client.HTTPSConnection(CLOUD_MODELS[provider][2], timeout=8)
        try:
            connection.request("GET", endpoint, headers=headers)
            status = connection.getresponse().status
        finally:
            connection.close()
        if status != 200:
            raise ValueError(f"Nhà cung cấp trả về HTTP {status}. Kiểm tra khóa và quyền truy cập.")

    def inventory(self):
        try:
            local = [name for name in self.ollama.models() if not cloud_provider(name)]
            ollama_status = "ready"
        except OllamaError:
            local, ollama_status = [], "unavailable"
        status = {"ollama": ollama_status, **dict.fromkeys(CLOUD_MODELS, "missing_key")}
        for provider, _, _ in self.hosted.values():
            status[provider] = "configured"
        return {"models": [*local, *self.hosted], "providers": status}

    def models(self):
        return self.inventory()["models"]

    def chat(self, model, system, user, *, temperature, num_predict=256, json_mode=False, history=(), output_schema=None):
        checkpoint()
        if not cloud_provider(model):
            return self.ollama.chat(model, system, user, temperature=temperature,
                                    num_predict=num_predict, json_mode=json_mode,
                                    **({"history": history} if history else {}),
                                    **({"output_schema": output_schema} if output_schema else {}))
        hosted = self.hosted
        if model not in hosted:
            raise OllamaError("Model đám mây chưa được cấu hình bằng API key tương ứng.")
        provider, model_id, key = hosted[model]
        if provider == "gemini":
            options = {"temperature": temperature, "maxOutputTokens": num_predict}
            if model_id == "gemini-2.5-flash":
                options["thinkingConfig"] = {"thinkingBudget": 0}
            if json_mode:
                options["responseMimeType"] = "application/json"
                if output_schema:
                    options["responseJsonSchema"] = output_schema
            payload = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [
                    {"role": "model" if row["role"] == "assistant" else "user",
                     "parts": [{"text": row["content"]}]}
                    for row in (*history, {"role": "user", "content": user})
                ],
                "generationConfig": options,
            }
            path, headers = f"/v1beta/models/{model_id}:generateContent", {"x-goog-api-key": key}
        else:
            payload = {"model": model_id, "stream": False, "temperature": temperature,
                       "max_completion_tokens": num_predict,
                       "messages": [{"role": "system", "content": system}, *history,
                                    {"role": "user", "content": user}]}
            if json_mode:
                payload["response_format"] = {"type": "json_object"}
                if output_schema and model_id in ("openai/gpt-oss-20b", "openai/gpt-oss-120b"):
                    payload["response_format"] = {"type": "json_schema", "json_schema": {
                        "name": "kmai_response", "strict": True, "schema": output_schema,
                    }}
            path, headers = "/openai/v1/chat/completions", {"Authorization": f"Bearer {key}"}
            if provider == "openai_compat":
                path = self.compat.path
                headers = headers if key else {}
                payload["max_tokens"] = payload.pop("max_completion_tokens")
        return self.request(provider, path, headers, payload)

    def request(self, provider, path, headers, payload):
        label = {"gemini": "Gemini", "groq": "Groq", "openai_compat": "OpenAI-compatible"}[provider]
        if provider == "openai_compat":
            url = self.compat
            connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
            conn = connection(url.hostname, url.port, timeout=self.timeout)
        else:
            conn = http.client.HTTPSConnection(CLOUD_MODELS[provider][2], timeout=self.timeout)
        try:
            conn.request("POST", path, json.dumps(payload).encode("utf-8"),
                         {"Content-Type": "application/json", **headers})
            response = conn.getresponse()
            if response.status != 200:
                hint = {429: "Đã chạm giới hạn lượt gọi hoặc quota.",
                        401: "Kiểm tra API key.", 403: "Kiểm tra quyền của API key.",
                        404: "Model chưa khả dụng với tài khoản này."}.get(response.status, "")
                raise OllamaError(f"{label} trả HTTP {response.status}. {hint}".strip())
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise OllamaError(f"Phản hồi {label} vượt giới hạn.")
            obj = json.loads(raw)
            if provider == "gemini":
                candidates = obj.get("candidates", [])
                if not candidates and obj.get("promptFeedback", {}).get("blockReason"):
                    return "", True
                choice = candidates[0]
                answer = "".join(part["text"] for part in choice.get("content", {}).get("parts", [])
                                 if "text" in part and not part.get("thought"))
                truncated = choice["finishReason"] != "STOP"
            else:
                choice = obj["choices"][0]
                answer = choice["message"].get("content") or ""
                truncated = choice["finish_reason"] != "stop"
            if not isinstance(answer, str) or len(answer) > 16384 or re.search(r"[\ud800-\udfff]", answer):
                raise ValueError
            return answer, truncated
        except TimeoutError as exc:
            raise OllamaError(f"{label} quá thời gian chờ.") from exc
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError,
                http.client.HTTPException) as exc:
            raise OllamaError(f"Không đọc được phản hồi từ {label}.") from exc
        finally:
            conn.close()
