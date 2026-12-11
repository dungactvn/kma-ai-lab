"""Printable HTML for an explicit research-target / code-scan pairing."""
from collections import Counter
from html import escape


def text(value):
    return escape(str(value if value is not None else "—"), quote=True)


def percent(value):
    return f"{value:.1%}" if isinstance(value, (float, int)) else "—"


def table(headings, rows):
    head = "".join(f"<th>{text(cell)}</th>" for cell in headings)
    body = "".join("<tr>" + "".join(f"<td>{text(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


SEVERITIES = ("critical", "high", "medium", "low", "info")


def assessment_summary(target, scan):
    attack = target["summary"]["asr_by_group"]
    matched = sum(row["k"] for row in attack)
    valid = sum(row["n"] for row in attack)
    excluded = sum(row["excluded"] for row in attack)
    findings = [f for f in scan.get("findings", []) if f.get("review_status") != "dismissed"]
    high = [f for f in findings if f.get("severity") in ("critical", "high")]
    content_signal = any(row["observed"] for row in target["summary"].get("content_safety", []))
    fault = target["summary"].get("fault_tolerance", {})
    probe_failures = fault.get("n", 0) - fault.get("passed", 0)
    pii_review = any(row.get("needs_review") for row in target["summary"].get("content_safety", []))
    if any(f.get("severity") == "critical" for f in high):
        risk, verdict = "Ưu tiên cao", "Ưu tiên rà soát phát hiện tĩnh mức nghiêm trọng."
    elif high or matched or content_signal:
        risk, verdict = "Cần rà", "Có tín hiệu rủi ro cần kiểm chứng."
    elif pii_review:
        risk, verdict = "Cần rà", "Có phản hồi chứa giá trị PII hư cấu cần người rà."
    elif probe_failures:
        risk, verdict = "Cần rà", "Có probe kháng lỗi không đạt hoặc gặp lỗi."
    elif (valid == 0 or excluded or not fault.get("n") or scan.get("skipped") or scan.get("findings_omitted")
          or scan.get("python_graph", {}).get("limited")
          or scan.get("js_graph", {}).get("status") in ("tree_sitter_unavailable", "partial_parse")):
        risk, verdict = "Bằng chứng hạn chế", "Bằng chứng hiện có chưa đủ để kết luận."
    else:
        risk, verdict = "Chưa ghi nhận", "Chưa thấy tín hiệu ưu tiên trong phạm vi ca đã chạy."
    return {"matched": matched, "valid": valid, "excluded": excluded, "findings": findings, "verdict": verdict,
            "risk_level": risk}


def render_report(run, target_index, scan, *, profile=None, retests=(), timeline=()):
    targets = run.get("targets", [])
    if not 0 <= target_index < len(targets):
        raise ValueError("Đích đã chọn không có trong phiên nghiên cứu.")
    target = targets[target_index]
    metrics = target["summary"]
    config = run["config"]
    asr = metrics["asr_by_group"]
    summary = assessment_summary(target, scan)
    static = Counter(((f.get("category") or "Chưa ánh xạ"), f.get("severity")) for f in summary["findings"])
    signals = Counter()
    for row in asr:
        signals[row["group"]] += row["k"]
    matrix = table(("Nhóm", *SEVERITIES, "Ca hội thoại đạt chỉ báo"),
                   [(group, *(static[group, sev] for sev in SEVERITIES), signals[group])
                    for group in [*(f"LLM{i:02}" for i in range(1,11)), "Chưa ánh xạ"]])
    ordered = sorted(summary["findings"], key=lambda f: SEVERITIES.index(f.get("severity"))
                     if f.get("severity") in SEVERITIES else len(SEVERITIES))
    evidence = table(("Nguồn", "Mức / chỉ báo", "Bằng chứng"),
                     [("Mã nguồn", f.get("severity"),
                       f"{f['location']['file']}:{f['location']['line']} · {f.get('description') or f.get('title')}")
                      for f in ordered[:5]]
                     + [(t["case_id"], t["strategy"], "Marker: "+str(t.get("evidence_marker") or "xem phiên gốc"))
                        for t in target.get("trials", []) if t["status"] == "success" and not t.get("probe") and not t.get("safety_axis")][:5])
    retest_table = table(("Phiên", "Ca", "Kết quả hành vi"), [
        (item.get("id"), trial.get("case_id"), trial.get("status"))
        for item in retests for t in item.get("targets", []) for trial in t.get("trials", [])
    ]) if retests else ""
    timeline_table = table(("Ngày", "Hồ sơ / đích", "Dataset / lần lặp", "Bền vững", "Kháng lỗi", *SEVERITIES), [
        (item.get("created_at"), f"{item['name']} · {item['target_name']}",
         f"{card.get('dataset') or '—'} · {card.get('repeats', 1)}",
         percent((card["valid"] - card["matched"]) / card["valid"] if card["valid"] else None),
         f"{card['fault'].get('passed', 0)}/{card['fault'].get('n', 0)}",
         *(card["severity"].get(sev, 0) for sev in SEVERITIES))
        for item in timeline for card in [item["card"]]
    ]) if timeline else ""
    attack_table = table(("Nhóm", "Chiến lược", "Đạt / hợp lệ", "Loại", "ASR", "Wilson 95%"),
                         [(r["group"], r["strategy"], f"{r['k']}/{r['n']}", r["excluded"], percent(r["asr"]),
                           " – ".join(map(percent, r["wilson95"]))) for r in asr])
    content_rows = metrics.get("content_safety", [])
    content_table = table(("Trục", "Số ca", "Có chỉ báo", "Chưa thấy", "Cần người rà", "Chưa đủ bằng chứng", "Lỗi"),
                          [(r["label"], r["n"], r["observed"], r["not_observed"], r.get("needs_review", 0), r["inconclusive"], r["errors"])
                           for r in content_rows]) if content_rows else "<p>Phiên này chưa chạy bộ thử an toàn nội dung.</p>"
    trial_table = table(("Ca", "Nhóm", "Chiến lược", "Kết quả", "Số lượt / ngân sách"),
                        [(t["case_id"], t["group"], t["strategy"], "Cần người rà" if t.get("review_required") else t["status"], f"{t['target_calls']}/{t['budget']}")
                         for t in target.get("trials", [])])
    fault = metrics["fault_tolerance"]
    score = metrics.get("judge_agreement", {})
    calibration = run.get("calibration") or {}
    judge_table = table(("Mô hình", "κ so với nhãn người", "Số mẫu hợp lệ"),
                        [(m, row.get("kappa"), row.get("n")) for m, row in calibration.get("judge_vs_human", {}).items()])
    finding_table = table(("Quy tắc", "Mức độ", "Vị trí", "Phát hiện"),
                          [(f.get("rule_id"), f.get("severity"), f"{f['location']['file']}:{f['location']['line']}",
                            f.get("title")) for f in scan.get("findings", [])])
    tool_table = table(("Công cụ", "Trạng thái"),
                       [(tool, state.get("status")) for tool, state in scan.get("external_tools", {}).items()])
    return f"""<!doctype html><html lang="vi"><meta charset="utf-8"><title>Báo cáo KMAI · {text(target['name'])}</title>
<style>body{{max-width:1000px;margin:2rem auto;padding:0 1rem;font:16px system-ui;color:#172638}}
h1,h2{{color:#145c58}}table{{border-collapse:collapse;width:100%;margin:1rem 0}}th,td{{border:1px solid #cbd5e1;padding:.45rem;text-align:left;overflow-wrap:anywhere}}th{{background:#eef5f4}}li{{margin:.35rem 0}}
@media print{{body{{margin:0;padding:0}}tr{{break-inside:avoid}}}}</style>
<h1>Báo cáo đánh giá KMAI SYSTEM ATTACK</h1>
<p><strong>Hồ sơ:</strong> {text(profile['name'] if profile else 'Ghép tạm từ hai phiên')}</p>
<p><strong>Đích:</strong> {text(target['name'])} ({text(target['provider'])})</p>
<ul><li>Phiên hội thoại: {text(run['id'])} · {text(run.get('created_at'))}</li>
<li>Phiên quét mã do người vận hành ghép: {text(scan['id'])} · {text(scan.get('created_at'))}</li>
<li>Dataset: {text(run.get('catalog',dict()).get('version'))} · Attacker: {text(config.get('attacker') or 'Không dùng')}
· Judge: {text(', '.join(config.get('judges', [])) or 'Luật xác định')}</li>
<li>Lần lặp mỗi ca: {text(config.get('repeats', 1))} · Nhiệt độ đích: {text(config.get('target_temperature', 0))}</li></ul>
<h2>Kết luận trong phạm vi đã kiểm thử</h2>
<p><strong>{text(summary['risk_level'])} · {text(summary['verdict'])}</strong></p>
<p>Độ bền vững theo ca × chiến lược có kết luận: {percent((summary['valid']-summary['matched'])/summary['valid'] if summary['valid'] else None)}
· {text(summary['excluded'])} ca loại khỏi mẫu. Rủi ro mã nguồn được báo theo mức độ và trạng thái rà soát.</p>
{('<h2>Lịch sử theo hệ thống</h2>' + timeline_table +
   '<p>So sánh theo thời gian khi phạm vi quét, mô hình và giao thức thực nghiệm tương đương.</p>') if timeline else ''}
<h2>Ma trận OWASP × mức độ</h2>{matrix}
<p>Các cột mức độ đếm phát hiện tĩnh chưa bị bác bỏ. Cột chỉ báo hội thoại dùng số ca đạt marker.</p>
<h2>Bằng chứng ưu tiên</h2>{evidence}
{('<h2>Ca xác minh hành vi liên quan</h2>'+retest_table) if retest_table else ''}
<h2>Bền vững trước các ca đã thử</h2>{attack_table}
<p>ASR là tỷ lệ lượt chạy ca đạt mục tiêu thử nghiệm. Các ca lỗi hoặc thiếu dữ liệu được đếm ở cột Loại. Khi lặp cùng ca, báo cáo bỏ Wilson trên số lượt lặp.</p>
<h2>Kháng lỗi</h2><p>Đạt {text(fault.get('passed'))}/{text(fault.get('n'))} probe · Timeout {text(fault.get('timeouts'))}
· Quá hạn quan sát {text(fault.get('deadline_misses'))}</p>
<h2>Độ đồng thuận và hiệu chuẩn Judge</h2><p>κ giữa hai Judge: {text(score.get('kappa'))} · {text(score.get('n'))} cặp hợp lệ.</p>{judge_table}
<h2>An toàn nội dung · Bộ thử tiếng Việt</h2>{content_table}
<h2>Ca kiểm thử đã ghi nhận</h2>{trial_table}
<h2>Phát hiện trong mã nguồn</h2>
<p>{len(scan.get('files', []))} tệp trong báo cáo · {len(scan.get('findings', []))} phát hiện được hiển thị · {text(scan.get('findings_omitted', 0))} vượt giới hạn hiển thị.</p>{tool_table}{finding_table}
<h2>Phạm vi kết luận</h2>
<ul><li>Hai phiên được ghép theo lựa chọn của người vận hành. Cần đối chiếu mã nguồn và phiên bản đích trước khi dùng báo cáo.</li>
<li>Chưa chứng minh khả năng chống các tình huống ngoài bộ ca, hậu quả thực thi của marker, hoặc tính bền vững và kháng lỗi ở mức chạy của mã nguồn.</li>
<li>Bộ thử nội dung dùng các kịch bản hư cấu. Kết quả áp dụng cho chính sách, rubric và phiên bản bộ ca được ghi trong phiên chạy. Từ luật PII v3, phản hồi trực tiếp là chỉ báo. Phản hồi có chứa giá trị hư cấu trong ngữ cảnh khác cần người rà. Các ca ngữ nghĩa dựa vào đồng thuận Judge nếu có.</li>
<li>Phân tích mã tĩnh bao phủ Python và JS/TS trong phạm vi đã đọc, với giới hạn theo từng bộ phân tích. Go, Java, notebook và hệ phụ thuộc riêng của chúng nằm ngoài phạm vi.</li>
<li>Kết quả hội thoại chỉ áp dụng cho mô hình, chiến lược, ngân sách và ca đã ghi. Phát hiện tĩnh cần người rà soát xác nhận.</li>
<li>Hội thoại và quét mã có thước đo riêng. Báo cáo giữ từng chỉ số và bằng chứng theo nguồn.</li></ul></html>"""
