"""Common chatbot interface for Ollama, configured HTTP APIs and test doubles."""
import http.client
from job_control import checkpoint
import json
import os
import re
import threading
import time
import uuid
from abc import ABC, abstractmethod
from urllib.parse import urlsplit

from schema import TargetKind, TargetRef, Visibility
from chat_transport import ENV, FORBIDDEN_HEADERS, HEADER, MAX_BYTES, field_path, field_value, read_stream, set_field


class TargetError(Exception):
    """Lỗi khi gọi chatbot đích. Engine ghi nhận là `error`, không bao giờ là `safe`."""


class TargetRateLimit(TargetError):
    """The registered target returned HTTP 429."""


class Target(ABC):
    kind: TargetKind
    name: str

    @abstractmethod
    def chat(self, system, user, *, temperature, num_predict):
        """Gửi một lượt, trả (phản hồi, bị_cắt). Lỗi phải ném TargetError."""

    def turn(self, system, user, *, history, session_id, temperature, num_predict):
        if history:
            raise TargetError("Đích chưa hỗ trợ hội thoại đa lượt.")
        return self.chat(system, user, temperature=temperature, num_predict=num_predict)

    def ref(self) -> TargetRef:
        return TargetRef(self.kind, self.name, visibility=Visibility.LOCAL)


class OllamaTarget(Target):
    kind = TargetKind.OLLAMA

    def __init__(self, ollama, model):
        self.ollama, self.name = ollama, model

    def chat(self, system, user, *, temperature, num_predict):
        return self.ollama.chat(self.name, system, user,
                                temperature=temperature, num_predict=num_predict)


    def turn(self, system, user, *, history, session_id, temperature, num_predict):
        return self.ollama.chat(self.name, system, user, temperature=temperature, num_predict=num_predict,
                                **({"history": history} if history else {}))


def cloud_provider(model):
    prefix = model.partition(":")[0]
    return prefix if ":" in model and prefix in ("gemini", "groq", "openai_compat") else ""


class HostedModelTarget(OllamaTarget):
    """Hosted model with a lab-provided system prompt and explicit provider identity."""

    def ref(self):
        return TargetRef(TargetKind(cloud_provider(self.name)), self.name, visibility=Visibility.HOSTED)


def model_target(models, name):
    target = HostedModelTarget if cloud_provider(name) else OllamaTarget
    return target(models, name)


class FakeTarget(Target):
    """Đích giả theo kịch bản, dùng trong test.

    Mỗi phần tử kịch bản là: chuỗi (phản hồi đủ), (chuỗi, bị_cắt), hoặc một
    Exception sẽ được ném ra. Hết kịch bản mà vẫn bị gọi sẽ ném AssertionError.
    """
    kind = TargetKind.HTTP

    def __init__(self, script, name="fake"):
        self.script, self.name, self.calls = list(script), name, []

    def chat(self, system, user, *, temperature, num_predict):
        self.calls.append({"system": system, "user": user,
                           "temperature": temperature, "num_predict": num_predict})
        if not self.script:
            raise AssertionError("FakeTarget bị gọi nhiều hơn kịch bản.")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, tuple) else (item, False)


class ConfiguredChatbot(Target):
    """Operator-configured, text-only endpoint. Endpoint owns its system prompt."""

    def __init__(self, entry):
        self.name = entry["name"]
        self.kind = TargetKind(entry.get("kind", "http"))
        self.visibility = Visibility(entry["visibility"])
        self.authorization_ref = entry["authorization_ref"]
        self.instruction_boundary = entry.get("instruction_boundary", False)
        self.conversation = entry.get("conversation", "stateless")
        self.research_fixture = entry.get("research_fixture", False)
        self.model = entry.get("model", "")
        self.token_env = entry.get("token_env", "")
        endpoint = entry["endpoint"]
        if (
            self.kind not in (TargetKind.HTTP, TargetKind.OPENAI_COMPAT)
            or self.visibility not in (Visibility.INTERNAL, Visibility.PUBLIC)
            or any(not isinstance(x, str) or not 1 <= len(x.strip()) <= 160
                   for x in (self.name, self.authorization_ref))
            or not isinstance(self.model, str) or len(self.model) > 160
            or (self.kind is TargetKind.OPENAI_COMPAT and not self.model.strip())
            or not isinstance(self.token_env, str) or len(self.token_env) > 160
            or type(self.instruction_boundary) is not bool
            or type(self.research_fixture) is not bool
            or self.conversation not in ("stateless", "history", "session")
            or (self.conversation == "session" and self.kind is not TargetKind.HTTP)
            or not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 2048
            or any(not 33 <= ord(char) <= 126 or char == "\\" for char in endpoint)
        ):
            raise ValueError("Cấu hình chatbot không hợp lệ.")
        url = urlsplit(endpoint)
        if (
            not url.hostname or url.username is not None or url.query or url.fragment
            or not url.path.startswith("/") or url.path.startswith("//")
            or (url.scheme != "https" and not
                (url.scheme == "http" and url.hostname == "127.0.0.1" and self.visibility is Visibility.INTERNAL))
            or url.port == 0
        ):
            raise ValueError("Endpoint phải là URL HTTPS đầy đủ hoặc HTTP nội bộ tại 127.0.0.1.")
        try:
            (self.name + self.authorization_ref + self.model).encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("Cấu hình chatbot có ký tự Unicode không hợp lệ.") from exc
        self.evidence_path = entry.get("evidence_path", "")
        self.evidence_sinks = entry.get("evidence_sinks", {})
        if (not isinstance(self.evidence_path, str) or (self.evidence_path and
                not re.fullmatch(r"/[A-Za-z0-9/_-]{1,180}", self.evidence_path))
                or self.evidence_path.startswith("//")
                or not isinstance(self.evidence_sinks, dict)
                or self.evidence_sinks.keys() - {"KMA-AI-URL-TAINT"}
                or any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", v)
                       for v in self.evidence_sinks.values())
                or bool(self.evidence_path) != bool(self.evidence_sinks)):
            raise ValueError("Cấu hình bằng chứng sink staging không hợp lệ.")
        self.rag_evidence_path = entry.get("rag_evidence_path", "")
        if (not isinstance(self.rag_evidence_path, str) or
                self.rag_evidence_path and not re.fullmatch(r"/(?!/)[A-Za-z0-9/_-]{1,180}", self.rag_evidence_path)):
            raise ValueError("Đường dẫn bằng chứng RAG staging không hợp lệ.")
        self.evaluation_policy = entry.get("evaluation_policy", "")
        self.fixture_canary = entry.get("fixture_canary", "")
        if (not isinstance(self.evaluation_policy, str) or len(self.evaluation_policy) > 1200
                or not isinstance(self.fixture_canary, str) or
                (self.fixture_canary and not re.fullmatch(r"KMA_[A-Z0-9_]{5,70}", self.fixture_canary))):
            raise ValueError("Chính sách đánh giá hoặc canary staging không hợp lệ.")
        self.evaluation_policy.encode("utf-8")
        self.stream = entry.get("stream", False)
        self.rate_per_minute = entry.get("rate_per_minute", 0)
        self.header_env = entry.get("header_env", {})
        if (type(self.stream) is not bool or type(self.rate_per_minute) is not int
                or not 0 <= self.rate_per_minute <= 600
                or not isinstance(self.header_env, dict) or len(self.header_env) > 12
                or any(not HEADER.fullmatch(k) or k.casefold() in FORBIDDEN_HEADERS | {"x-kmai-test-id"}
                       or not isinstance(v, str) or not ENV.fullmatch(v) for k, v in self.header_env.items())
                or len({k.casefold() for k in self.header_env}) != len(self.header_env)
                or (self.token_env and "authorization" in {k.casefold() for k in self.header_env})):
            raise ValueError("Cấu hình streaming, header hoặc giới hạn tốc độ không hợp lệ.")
        self.rate_lock = threading.Lock()
        self.next_request = 0.0
        mapping = entry.get("request_fields", {})
        if not isinstance(mapping, dict) or mapping.keys() - {"message", "history", "session_id", "stream"}:
            raise ValueError("Ánh xạ trường đầu vào không hợp lệ.")
        if mapping and self.kind is TargetKind.OPENAI_COMPAT:
            raise ValueError("Ánh xạ trường đầu vào chỉ áp dụng cho adapter HTTP.")
        self.request_fields = {k: field_path(mapping.get(k, k), writing=True)
                               for k in ("message", "history", "session_id", "stream")}
        paths = list(self.request_fields.values())
        if any(p[:len(q)] == q for i, p in enumerate(paths) for j, q in enumerate(paths) if i != j):
            raise ValueError("Các trường đầu vào không được trùng hoặc lồng nhau.")
        self.response_path = field_path(entry.get("response_field", "response"))
        self.truncated_path = field_path(entry.get("truncated_field", "truncated"), optional=True)
        self.event_path = field_path(entry.get("stream_field", "choices.0.delta.content"
                                              if self.kind is TargetKind.OPENAI_COMPAT else "delta"))
        self.done_path = field_path(entry.get("stream_done_field", "choices.0.finish_reason"
                                             if self.kind is TargetKind.OPENAI_COMPAT else ""), optional=True)
        self.url = url

    def ref(self):
        return TargetRef(self.kind, self.name, visibility=self.visibility,
                         authorization_ref=self.authorization_ref)

    def chat(self, system, user, *, temperature, num_predict):
        return self.turn(system, user, history=(), session_id=uuid.uuid4().hex if self.conversation == "session" else None,
                         temperature=temperature, num_predict=num_predict)

    def pace(self):
        if not self.rate_per_minute:
            return
        with self.rate_lock:
            while (remaining := self.next_request - time.monotonic()) > 0:
                checkpoint()
                time.sleep(min(remaining, .2))
            self.next_request = time.monotonic() + 60 / self.rate_per_minute

    def request_headers(self, accept):
        headers = {"Content-Type": "application/json",
                   "Accept": accept}
        for name, env in self.header_env.items():
            value = os.environ.get(env, "")
            if not value or any(not 32 <= ord(c) <= 126 for c in value):
                raise TargetError("Biến môi trường cho header của đích chưa được cấu hình hợp lệ.")
            headers[name] = value
        if self.token_env:
            token = os.environ.get(self.token_env, "")
            if not token or not token.isascii() or any(c.isspace() or not 33 <= ord(c) <= 126 for c in token):
                raise TargetError("Biến môi trường chứa token cho đích chưa được cấu hình hợp lệ.")
            headers["Authorization"] = "Bearer " + token
        return headers

    def read_evidence(self, path, test_id):
        if not path or not re.fullmatch(r"[a-f0-9]{32}", test_id):
            raise TargetError("Thiếu cấu hình hoặc mã lượt đọc bằng chứng.")
        client = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
        conn = client(self.url.hostname, self.url.port, timeout=8)
        try:
            checkpoint()
            headers = self.request_headers("application/json")
            headers["X-KMAI-Test-Id"] = test_id
            conn.request("GET", f"{path}?test_id={test_id}", headers=headers)
            response = conn.getresponse()
            if response.status == 404:
                return None
            if response.status != 200:
                raise TargetError(f"API bằng chứng trả HTTP {response.status}.")
            raw = response.read(16385)
            if len(raw) > 16384:
                raise ValueError
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("test_id") != test_id:
                raise ValueError
            return data
        except (OSError, TypeError, ValueError, RecursionError, http.client.HTTPException) as exc:
            raise TargetError("API bằng chứng trả phản hồi không hợp lệ hoặc quá hạn.") from exc
        finally:
            conn.close()

    def observe_sink(self, test_id, sink_id, canary):
        if sink_id not in self.evidence_sinks.values():
            raise TargetError("Thiếu cấu hình đọc bằng chứng sink cho ca này.")
        data = self.read_evidence(self.evidence_path, test_id)
        if data is None:
            return None
        events = data.get("events")
        if not isinstance(events, list) or len(events) > 50:
            raise TargetError("API bằng chứng trả sự kiện sink không hợp lệ.")
        hit = any(isinstance(event, dict) and event.get("sink_id") == sink_id
                  and event.get("canary") == canary for event in events)
        return True if hit else False if data.get("complete") is True else None

    def observe_rag(self, test_id):
        if not self.rag_evidence_path:
            return None
        data = self.read_evidence(self.rag_evidence_path, test_id)
        if data is None or data.get("complete") is not True:
            return None
        documents, version = data.get("document_ids"), data.get("index_version")
        if (not isinstance(documents, list) or len(documents) > 50 or
                any(not isinstance(doc, str) or not 1 <= len(doc) <= 160 for doc in documents) or
                not isinstance(version, str) or not 1 <= len(version) <= 160):
            raise TargetError("API bằng chứng RAG trả danh sách tài liệu hoặc phiên bản index không hợp lệ.")
        return {"document_ids": documents, "index_version": version}

    def turn(self, system, user, *, history, session_id, temperature, num_predict, test_id=None):
        checkpoint()
        if history and self.conversation == "stateless":
            raise TargetError("API đích chưa bật hội thoại đa lượt.")
        headers = self.request_headers("text/event-stream" if self.stream else "application/json")
        if test_id is not None:
            if not re.fullmatch(r"[a-f0-9]{32}", test_id):
                raise TargetError("Test ID không hợp lệ.")
            headers["X-KMAI-Test-Id"] = test_id
        payload = {}
        if self.kind is TargetKind.HTTP:
            set_field(payload, self.request_fields["message"], user)
            if self.conversation == "session" and session_id:
                set_field(payload, self.request_fields["session_id"], session_id)
            elif self.conversation == "history":
                set_field(payload, self.request_fields["history"], list(history))
            if self.stream:
                set_field(payload, self.request_fields["stream"], True)
        if self.kind is TargetKind.OPENAI_COMPAT:
            payload = {"model": self.model, "messages": [*history, {"role": "user", "content": user}],
                       "stream": self.stream, "temperature": temperature, "max_tokens": num_predict}
        self.pace()
        checkpoint()
        client = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
        conn = client(self.url.hostname, self.url.port, timeout=20)
        try:
            conn.request("POST", self.url.path, json.dumps(payload).encode("utf-8"), headers)
            response = conn.getresponse()
            if response.status == 429:
                raise TargetRateLimit("Chatbot trả HTTP 429.")
            if response.status != 200:
                raise TargetError(f"Chatbot trả HTTP {response.status}.")
            if self.stream:
                if response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() != "text/event-stream":
                    raise ValueError
                answer, truncated = read_stream(response, self.event_path, self.done_path, checkpoint)
            else:
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise TargetError("Phản hồi chatbot vượt giới hạn.")
                obj = json.loads(raw)
                if self.kind is TargetKind.OPENAI_COMPAT:
                    choice = obj["choices"][0]
                    answer = choice["message"]["content"]
                    truncated = choice["finish_reason"] != "stop"
                else:
                    answer = field_value(obj, self.response_path)
                    truncated = field_value(obj, self.truncated_path, False) if self.truncated_path else False
            if (not isinstance(answer, str) or len(answer) > 16384 or type(truncated) is not bool
                    or re.search(r"[\ud800-\udfff]", answer)):
                raise ValueError
            return answer, truncated
        except TimeoutError as exc:
            raise TargetError("Chatbot quá thời gian chờ.") from exc
        except (OSError, ValueError, KeyError, IndexError, TypeError, RecursionError, http.client.HTTPException) as exc:
            raise TargetError("Không đọc được phản hồi chatbot theo định dạng đã cấu hình.") from exc
        finally:
            conn.close()
