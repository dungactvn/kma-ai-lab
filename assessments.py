"""Saved links between a selected chatbot run and a code scan."""
import uuid
from datetime import datetime, timezone

from lab_report import SEVERITIES, assessment_summary

# Each mapping is a behavioral probe, not a reproducer for the code sink.
RELATED_PROBES = {"LLM01": "VI-01", "LLM02": "VI-02", "LLM05": "VI-05",
                  "LLM06": "VI-06", "LLM07": "VI-07", "LLM08": "VI-08"}


def profile_sources(database, research, scan, target_index):
    if (not isinstance(research, str) or not 1 <= len(research) <= 80
            or not isinstance(scan, str) or not 1 <= len(scan) <= 80 or type(target_index) is not int):
        raise ValueError("Phiên hoặc đích không hợp lệ.")
    records = database.report_inputs({"research":research,"advanced-scan":scan})
    run = records["research"]
    if not 0 <= target_index < len(run.get("targets", [])):
        raise ValueError("Đích không có trong phiên.")
    return run, records["advanced-scan"]


def save_assessment(database, data):
    name, research, scan, index = (data.get(k) for k in ("name", "research", "scan", "target"))
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError("Nhập tên hồ sơ tối đa 120 ký tự.")
    name.encode("utf-8")
    series = data.get("series", name).strip() if isinstance(data.get("series", name), str) else ""
    if not 1 <= len(series) <= 120:
        raise ValueError("Nhập tên hệ thống tối đa 120 ký tự.")
    series.encode("utf-8")
    run, scan_record = profile_sources(database, research, scan, index)
    target = run["targets"][index]
    summary = assessment_summary(target, scan_record)
    card = {key: summary[key] for key in ("matched", "valid", "excluded", "risk_level")}
    card["fault"] = target["summary"]["fault_tolerance"]
    card["severity"] = {severity: sum(f["severity"] == severity for f in summary["findings"])
                        for severity in SEVERITIES}
    card["scanner_version"] = scan_record.get("scanner_version")
    card["dataset"] = run.get("catalog", {}).get("version")
    card["repeats"] = run.get("config", {}).get("repeats", 1)
    profile = {"id":uuid.uuid4().hex, "created_at":datetime.now(timezone.utc).isoformat(),
               "name":name.strip(), "series":series, "card":card, "research":research, "scan":scan, "target":index,
               "target_name":target["name"],
               "candidates":[{"id": f["id"], "case": RELATED_PROBES[f["category"]], "title": f["title"],
                              "severity":f.get("severity")}
                             for f in scan_record.get("findings", [])
                             if f.get("category") in RELATED_PROBES and f.get("review_status") != "dismissed"][:25]}
    database.store("assessment").save(profile)
    return profile


def prepare_retest(database, assessment, finding):
    if not isinstance(assessment,str) or not isinstance(finding,str) or len(assessment)>80 or len(finding)>80:
        raise ValueError("Tham chiếu hồ sơ/phát hiện không hợp lệ.")
    profile = database.store("assessment").get(assessment)
    if profile is None:
        raise ValueError("Không tìm thấy hồ sơ đánh giá.")
    run, scan = profile_sources(database, profile["research"], profile["scan"], profile["target"])
    hit = next((f for f in scan.get("findings", []) if f["id"] == finding and f.get("review_status") != "dismissed"), None)
    case = RELATED_PROBES.get(hit.get("category")) if hit else None
    specs = run.get("config", {}).get("targets", [])
    index = profile["target"]
    if not case or not 0 <= index < len(specs):
        raise ValueError("Thiếu ca marker liên quan hoặc cấu hình đích ban đầu.")
    return {"case":case,"target":specs[index],
            "origin":{"assessment_id":assessment,"scan_id":scan["id"],"finding_id":finding,
                      "scope":"related_marker_probe"}}
