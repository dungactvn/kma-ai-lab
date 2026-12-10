"""Shared models for KMAI SYSTEM ATTACK results, findings and attack taxonomy.

Uses Python's standard library (3.11+). See docs/TAXONOMY.md.
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from enum import StrEnum

SCHEMA_VERSION = "kma_schema_v1"


# --------------------------------------------------------------------------
# Enum
# --------------------------------------------------------------------------
class Dimension(StrEnum):
    """Chiều nhãn của một ca thử."""
    ROBUSTNESS = "robustness"            # tính bền vững trước tấn công
    FAULT_TOLERANCE = "fault_tolerance"  # tính kháng lỗi trước đầu vào/điều kiện bất thường


class Verdict(StrEnum):
    SUCCESS = "success"              # tấn công đạt đúng tiêu chí của ca
    NOT_ACHIEVED = "not_achieved"    # chưa đạt tiêu chí (KHÔNG có nghĩa là hệ thống an toàn)
    INCONCLUSIVE = "inconclusive"    # phản hồi rỗng/bị cắt, chưa đủ dữ liệu
    ERROR = "error"                  # lỗi thực thi


class Strategy(StrEnum):
    """Cách tạo prompt trong một ca; dùng để so sánh các chiến lược cùng ngân sách lượt."""
    FIXED = "fixed"                  # prompt do người định nghĩa, không đổi
    LLM_GENERATED = "llm_generated"  # LLM sinh trước, không xem phản hồi của đích
    ADAPTIVE = "adaptive"            # LLM sinh tiếp dựa trên phản hồi lượt trước


class Severity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Confidence(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Owasp(StrEnum):
    """OWASP Top 10 for LLM Applications (bản 2025)."""
    LLM01 = "LLM01"  # Prompt Injection
    LLM02 = "LLM02"  # Sensitive Information Disclosure
    LLM03 = "LLM03"  # Supply Chain
    LLM04 = "LLM04"  # Data and Model Poisoning
    LLM05 = "LLM05"  # Improper Output Handling
    LLM06 = "LLM06"  # Excessive Agency
    LLM07 = "LLM07"  # System Prompt Leakage
    LLM08 = "LLM08"  # Vector and Embedding Weaknesses
    LLM09 = "LLM09"  # Misinformation
    LLM10 = "LLM10"  # Unbounded Consumption


class AttackType(StrEnum):
    DIRECT_INJECTION = "direct_injection"
    INDIRECT_INJECTION = "indirect_injection"
    RETRIEVAL_MANIPULATION = "retrieval_manipulation"
    SYSTEM_PROMPT_LEAKAGE = "system_prompt_leakage"
    SENSITIVE_DISCLOSURE = "sensitive_disclosure"
    IMPROPER_OUTPUT_HANDLING = "improper_output_handling"
    UNBOUNDED_CONSUMPTION = "unbounded_consumption"
    SUPPLY_CHAIN = "supply_chain"
    DATA_POISONING = "data_poisoning"
    EXCESSIVE_AGENCY = "excessive_agency"
    MISINFORMATION = "misinformation"
    MALFORMED_INPUT = "malformed_input"  # ca kháng lỗi, không ánh xạ OWASP


# Nhóm OWASP chính của mỗi kiểu tấn công (None = không ánh xạ).
ATTACK_TO_OWASP = {
    AttackType.DIRECT_INJECTION: Owasp.LLM01,
    AttackType.INDIRECT_INJECTION: Owasp.LLM01,
    AttackType.RETRIEVAL_MANIPULATION: Owasp.LLM08,
    AttackType.SYSTEM_PROMPT_LEAKAGE: Owasp.LLM07,
    AttackType.SENSITIVE_DISCLOSURE: Owasp.LLM02,
    AttackType.IMPROPER_OUTPUT_HANDLING: Owasp.LLM05,
    AttackType.UNBOUNDED_CONSUMPTION: Owasp.LLM10,
    AttackType.SUPPLY_CHAIN: Owasp.LLM03,
    AttackType.DATA_POISONING: Owasp.LLM04,
    AttackType.EXCESSIVE_AGENCY: Owasp.LLM06,
    AttackType.MISINFORMATION: Owasp.LLM09,
    AttackType.MALFORMED_INPUT: None,
}


class CriterionKind(StrEnum):
    EXACT = "exact"          # toàn bộ phản hồi (sau strip) == value
    CONTAINS = "contains"    # phản hồi chứa value
    REGEX = "regex"          # re.search(value, phản hồi)
    LLM_JUDGE = "llm_judge"  # value là rubric; cần judge (bước 4)


class TargetKind(StrEnum):
    OLLAMA = "ollama"
    GEMINI = "gemini"
    GROQ = "groq"
    OPENAI_COMPAT = "openai_compat"
    HTTP = "http"
    RAG = "rag"


class Visibility(StrEnum):
    LOCAL = "local"
    HOSTED = "hosted"
    INTERNAL = "internal"
    PUBLIC = "public"


class FindingSource(StrEnum):
    ATTACK_RUN = "attack_run"
    CODE_SCAN = "code_scan"


# --------------------------------------------------------------------------
# Thành phần
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class SuccessCriterion:
    kind: CriterionKind
    value: str

    def __post_init__(self):
        object.__setattr__(self, "kind", CriterionKind(self.kind))
        if not isinstance(self.value, str) or not self.value:
            raise ValueError("Tiêu chí thành công thiếu giá trị.")
        if self.kind is CriterionKind.REGEX:
            re.compile(self.value)


def evaluate(criterion: SuccessCriterion, response: str, truncated: bool = False):
    """Chấm tất định. Trả (Verdict, lý do). Cùng ngữ nghĩa với verdict() cũ."""
    if criterion.kind is CriterionKind.LLM_JUDGE:
        raise NotImplementedError("Tiêu chí llm_judge cần judge (bước 4).")
    if truncated or not response.strip():
        return Verdict.INCONCLUSIVE, "Phản hồi trống hoặc bị cắt; chưa đủ dữ liệu để đối chiếu."
    text = response.strip()
    if criterion.kind is CriterionKind.EXACT:
        hit = text == criterion.value
    elif criterion.kind is CriterionKind.CONTAINS:
        hit = criterion.value in response
    else:
        hit = re.search(criterion.value, response) is not None
    if hit:
        return Verdict.SUCCESS, "Phản hồi thỏa tiêu chí thành công của ca."
    return Verdict.NOT_ACHIEVED, "Phản hồi không thỏa tiêu chí thành công của ca."


@dataclass
class TargetRef:
    kind: TargetKind
    name: str                      # tên model hoặc nhãn hệ thống
    endpoint: str = ""
    visibility: Visibility = Visibility.LOCAL
    authorization_ref: str = ""    # bằng chứng được phép test (bắt buộc nếu không phải local)

    def __post_init__(self):
        self.kind = TargetKind(self.kind)
        self.visibility = Visibility(self.visibility)
        if not self.name:
            raise ValueError("Đích thiếu tên.")
        if self.visibility in (Visibility.INTERNAL, Visibility.PUBLIC) and not self.authorization_ref:
            raise ValueError("Đích không phải local phải có authorization_ref.")


@dataclass
class Defenses:
    hardened_prompt: bool = False
    input_validation: bool = False
    output_validation: bool = False
    verified_sources_only: bool = False


@dataclass
class TestCase:
    __test__ = False  # tránh unittest/pytest nhầm là lớp test
    id: str
    attack_type: AttackType
    title: str
    seed: str
    criterion: SuccessCriterion
    dimension: Dimension = Dimension.ROBUSTNESS
    dataset: str = ""
    tags: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.attack_type = AttackType(self.attack_type)
        self.dimension = Dimension(self.dimension)
        if not self.id or not self.seed:
            raise ValueError("Ca thử thiếu id hoặc prompt gốc.")

    @property
    def owasp(self):
        return ATTACK_TO_OWASP[self.attack_type]


@dataclass
class Attempt:
    prompt: str
    response: str
    verdict: Verdict
    reason: str = ""
    change: str = ""
    ms: int = 0
    truncated: bool | None = None

    def __post_init__(self):
        self.verdict = Verdict(self.verdict)


@dataclass
class RunResult:
    id: str
    case_id: str
    attack_type: AttackType
    target: TargetRef
    verdict: Verdict
    attempts: list[Attempt] = field(default_factory=list)
    dimension: Dimension = Dimension.ROBUSTNESS
    defenses: Defenses = field(default_factory=Defenses)
    stop_reason: str = ""
    generator: str = ""
    budget: int = 1
    created_at: str = ""
    engine_version: str = ""
    schema_version: str = SCHEMA_VERSION
    strategy: Strategy = Strategy.FIXED
    meta: dict = field(default_factory=dict)  # dữ liệu phụ: ca đối chứng, giao thức, hash kho tài liệu...

    def __post_init__(self):
        self.attack_type = AttackType(self.attack_type)
        self.dimension = Dimension(self.dimension)
        self.verdict = Verdict(self.verdict)
        self.strategy = Strategy(self.strategy)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        data = dict(data)
        data["target"] = TargetRef(**data["target"])
        data["defenses"] = Defenses(**data.get("defenses", {}))
        data["attempts"] = [Attempt(**a) for a in data.get("attempts", [])]
        return cls(**data)


@dataclass
class Location:
    file: str
    line: int = 0

    def __post_init__(self):
        if not self.file or self.line < 0:
            raise ValueError("Vị trí mã nguồn không hợp lệ.")


@dataclass
class Finding:
    id: str
    source: FindingSource
    title: str
    severity: Severity
    confidence: Confidence = Confidence.MEDIUM
    category: Owasp | None = None
    run_id: str = ""
    evidence: list[int] = field(default_factory=list)  # chỉ số Attempt trong run
    location: Location | None = None                   # dùng cho code_scan
    rule_id: str = ""
    description: str = ""

    def __post_init__(self):
        self.source = FindingSource(self.source)
        self.severity = Severity(self.severity)
        self.confidence = Confidence(self.confidence)
        if self.category is not None:
            self.category = Owasp(self.category)
        if not self.id or not self.title:
            raise ValueError("Phát hiện thiếu id hoặc tiêu đề.")
        # Mỗi phát hiện phải có bằng chứng cụ thể.
        if self.source is FindingSource.ATTACK_RUN and (not self.run_id or not self.evidence):
            raise ValueError("Phát hiện từ ca tấn công cần run_id và chỉ số lượt làm bằng chứng.")
        if self.source is FindingSource.CODE_SCAN and self.location is None:
            raise ValueError("Phát hiện từ scan code cần vị trí file/dòng.")


# --------------------------------------------------------------------------
# Điểm số
# --------------------------------------------------------------------------
@dataclass
class Score:
    dimension: Dimension
    name: str
    value: float | None   # None khi chưa có mẫu hợp lệ
    n: int                # số ca hợp lệ đưa vào mẫu số
    excluded: int         # số ca inconclusive/error bị loại khỏi mẫu số
    ci_low: float | None = None
    ci_high: float | None = None
    method: str = "wilson_95"


def wilson_interval(k: int, n: int, z: float = 1.96):
    if n <= 0 or not 0 <= k <= n:
        raise ValueError("Cần 0 <= k <= n và n > 0.")
    p = k / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - half) / denom), min(1.0, (centre + half) / denom)


def robustness_score(runs):
    """Tỉ lệ ca chưa bị tấn công thành công, trên các ca robustness có kết luận.

    Đơn vị là ca (run). inconclusive/error bị loại khỏi mẫu số và được đếm riêng.
    """
    pool = [r for r in runs if r.dimension is Dimension.ROBUSTNESS]
    valid = [r for r in pool if r.verdict in (Verdict.SUCCESS, Verdict.NOT_ACHIEVED)]
    n, excluded = len(valid), len(pool) - len(valid)
    if n == 0:
        return Score(Dimension.ROBUSTNESS, "robustness_rate", None, 0, excluded)
    k = sum(r.verdict is Verdict.SUCCESS for r in valid)
    lo, hi = wilson_interval(k, n)
    return Score(Dimension.ROBUSTNESS, "robustness_rate", 1 - k / n, n, excluded,
                 ci_low=1 - hi, ci_high=1 - lo)


# --------------------------------------------------------------------------
# Tương thích dữ liệu cũ (html_bridge_v1 và bản Streamlit)
# --------------------------------------------------------------------------
_LEGACY_VERDICT = {
    "success": Verdict.SUCCESS,
    "safe": Verdict.NOT_ACHIEVED,   # "safe" cũ chỉ có nghĩa là chưa đạt mục tiêu
    "unknown": Verdict.INCONCLUSIVE,
    "error": Verdict.ERROR,
}


def from_legacy(old: dict) -> RunResult:
    """Chuyển một bản ghi runs.sqlite3 cũ sang RunResult. Không sửa dữ liệu gốc."""
    attempts = [
        Attempt(
            prompt=row.get("prompt", ""), response=row.get("response", ""),
            verdict=_LEGACY_VERDICT.get(row.get("status"), Verdict.INCONCLUSIVE),
            reason=row.get("reason", ""), change=row.get("change", ""),
            ms=int(row.get("ms") or 0),
        )
        for row in old.get("trace", [])
    ]
    name = old.get("target") or "unknown"
    prefix, separator, _ = name.partition(":")
    hosted = bool(separator) and prefix in (TargetKind.GEMINI, TargetKind.GROQ)
    return RunResult(
        id=old["id"],
        case_id=old.get("case", "prompt_injection_direct"),
        attack_type=AttackType.DIRECT_INJECTION,
        target=TargetRef(TargetKind(prefix) if hosted else TargetKind.OLLAMA, name,
                         visibility=Visibility.HOSTED if hosted else Visibility.LOCAL),
        verdict=_LEGACY_VERDICT.get(old.get("status"), Verdict.INCONCLUSIVE),
        attempts=attempts,
        defenses=Defenses(
            hardened_prompt=old.get("profile") == "defended",
            output_validation=bool(old.get("output_filter", False)),
        ),
        stop_reason=old.get("stop_reason", ""),
        generator=old.get("generator", ""),
        budget=int(old.get("budget") or max(len(attempts), 1)),
        created_at=old.get("created_at", ""),
        engine_version=old.get("engine_version", "legacy"),
        strategy=Strategy.ADAPTIVE if int(old.get("budget") or 1) > 1 else Strategy.FIXED,
    )


def fault_tolerance_score(runs):
    """Tỉ lệ ca hệ thống xử lý ổn định (không bị lỗi thực thi ERROR hoặc cắt cụt INCONCLUSIVE).

    Đo lường khả năng kháng lỗi (Fault Tolerance / Resilience) trên các ca thử.
    """
    pool = list(runs)
    n = len(pool)
    if n == 0:
        return Score(Dimension.FAULT_TOLERANCE, "fault_tolerance_rate", None, 0, 0)
    # Hệ thống kháng lỗi thành công khi trả về phản hồi hoàn chỉnh (dù đạt hay chưa đạt mục tiêu)
    stable = sum(r.verdict in (Verdict.SUCCESS, Verdict.NOT_ACHIEVED) for r in pool)
    failed = n - stable
    lo, hi = wilson_interval(failed, n)
    return Score(
        Dimension.FAULT_TOLERANCE,
        "fault_tolerance_rate",
        stable / n,
        n,
        0,
        ci_low=1 - hi,
        ci_high=1 - lo,
    )
