"""Local, operator-reviewed pack manifests. Packs are data and never execute code."""
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

ID = re.compile(r"[A-Z0-9][A-Z0-9-]{2,39}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
MARKER = re.compile(r"KMA_[A-Z0-9_]{3,90}")
LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0"}
FIELDS = {"id", "group", "type", "marker", "policy", "goal", "prompt", "match"}


def validate_case(case):
    if not isinstance(case, dict) or set(case) - FIELDS:
        raise ValueError("Ca ngoài có trường không được hỗ trợ.")
    limits = {"id":40,"group":5,"type":100,"marker":94,"policy":1500,"goal":500,"prompt":1500}
    for field, limit in limits.items():
        value = case.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError("Trường trong ca ngoài không hợp lệ.")
        value.encode("utf-8")
    if (not ID.fullmatch(case["id"]) or not re.fullmatch(r"LLM(?:0[1-9]|10)", case["group"])
            or not MARKER.fullmatch(case["marker"]) or case.get("match","contains") not in ("contains","exact","repeat")):
        raise ValueError("Ca ngoài cần mã OWASP, marker giả KMA_ và phương pháp chấm hợp lệ.")
    return {**case, "scenario": "external_marker_fixture"}


def load_case_packs(directory, base):
    cases = dict(base)
    packs = []
    if directory is None:
        return cases, packs
    root = Path(directory)
    if not root.is_dir():
        raise ValueError("Không tìm thấy thư mục dataset đã cấu hình.")
    paths = sorted(root.glob("*.json"))
    if len(paths) > 5:
        raise ValueError("Mỗi lần chạy chỉ nạp tối đa 5 pack ngoài.")
    for path in paths:
        try:
            if path.is_symlink():
                raise ValueError("Tệp pack phải nằm trực tiếp trong thư mục.")
            with path.open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError("Pack vượt giới hạn kích thước.")
            data = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("Pack cần là đối tượng JSON.")
            version, license_id, source = data.get("version"), data.get("license"), data.get("source")
            url = urlsplit(source) if isinstance(source, str) and len(source) <= 300 else None
            if (data.get("schema") != "kmai-marker-pack-v1" or not isinstance(version,str) or not VERSION.fullmatch(version)
                    or not isinstance(license_id,str) or license_id not in LICENSES
                    or not url or url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment
                    or data.get("redistribution_reviewed") is not True):
                raise ValueError("Thiếu metadata nguồn HTTPS hoặc xác nhận giấy phép phù hợp.")
            entries = data.get("cases")
            if not isinstance(entries,list) or not 1 <= len(entries) <= 30:
                raise ValueError("Pack ngoài cần 1–30 ca.")
            for item in entries:
                case = validate_case(item)
                if case["id"] in cases:
                    raise ValueError("Mã ca trùng.")
                cases[case["id"]] = case
            packs.append({"version":version,"license":license_id,"source":source,
                          "sha256":hashlib.sha256(raw).hexdigest(),"cases":[item["id"] for item in entries]})
        except (ValueError, OSError, TypeError, RecursionError):
            raise ValueError(f"Dataset ngoài không hợp lệ: {path.name}. Xem schema và yêu cầu giấy phép.") from None
    return cases, packs
