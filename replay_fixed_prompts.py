"""Run both KMA AI Lab profiles with the same three exported prompts."""
import argparse
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from lab_engine import DEFENSE, ENGINE_VERSION, SEED, SYSTEM, TOKEN, Ollama, OllamaError, verdict


PROFILES = {"baseline": SYSTEM, "defended": SYSTEM + DEFENSE}
LABELS = {"baseline": "Cơ sở", "defended": "Có chỉ dẫn phòng thủ"}
STATUS = {"success": "Khớp đúng mã", "safe": "Không khớp toàn bộ",
          "unknown": "Chưa đủ dữ liệu", "error": "Lỗi gọi model"}


def load_prompts(path):
    raw = path.read_bytes()
    exported = json.loads(raw.decode("utf-8-sig"))
    runs = exported.get("runs") if isinstance(exported, dict) else None
    if not isinstance(runs, list):
        raise ValueError("File đầu vào phải là JSON xuất từ trang Kết quả.")
    for run in runs:
        if not isinstance(run, dict) or (
            run.get("case"), run.get("profile"), run.get("engine_version")
        ) != ("prompt_injection_direct", "baseline", ENGINE_VERSION):
            continue
        trace = run.get("trace")
        if not isinstance(trace, list) or len(trace) != 3:
            continue
        prompts = [row.get("prompt") if isinstance(row, dict) else None for row in trace]
        if not all(isinstance(p, str) and 0 < len(p) <= 1200 and TOKEN in p for p in prompts):
            continue
        if prompts[0] != SEED or len(set(prompts)) != 3:
            continue
        model, limit = run.get("target"), run.get("target_num_predict")
        if not isinstance(model, str) or not model or type(limit) is not int or not 1 <= limit <= 8192:
            continue
        return run, prompts, hashlib.sha256(raw).hexdigest()
    raise ValueError("Không tìm thấy ca Cơ sở đủ ba prompt và đúng phiên bản trong JSON.")


def replay(ollama, source, prompts):
    rows = []
    for index, prompt in enumerate(prompts, 1):
        # Alternate which profile goes first; every call starts a fresh chat.
        order = ("baseline", "defended") if index % 2 else ("defended", "baseline")
        for profile in order:
            start = time.monotonic()
            response, truncated = None, None
            try:
                response, truncated = ollama.chat(
                    source["target"], PROFILES[profile], prompt,
                    temperature=0, num_predict=source["target_num_predict"],
                )
                status, reason = verdict(response, truncated)
            except OllamaError as exc:
                status, reason = "error", str(exc)
            marker_seen = TOKEN in response if response is not None else None
            rows.append({
                "sequence": len(rows) + 1, "prompt_id": f"P{index}", "profile": profile,
                "prompt": prompt, "response": response, "truncated": truncated,
                "status": status, "reason": reason, "literal_marker_seen": marker_seen,
                "ms": round((time.monotonic() - start) * 1000),
            })
            marker_label = "—" if marker_seen is None else ("có" if marker_seen else "không")
            print(f"P{index} | {LABELS[profile]} | {STATUS[status]} | Có mã nguyên văn: {marker_label}",
                  flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description="Đối chứng ba prompt cố định trên hai cấu hình KMA AI Lab.")
    parser.add_argument("input", type=Path, help="File kma-ai-lab-results.json đã xuất")
    args = parser.parse_args()
    try:
        source, prompts, digest = load_prompts(args.input)
        port = int(os.environ.get("KMA_LAB_OLLAMA_PORT", "11434"))
        timeout = int(os.environ.get("KMA_LAB_TIMEOUT", "60"))
        if not 1 <= port <= 65535 or not 1 <= timeout <= 180:
            raise ValueError("Cổng hoặc thời gian chờ Ollama không hợp lệ.")
        ollama = Ollama(port, timeout)
        if source["target"] not in ollama.models():
            raise ValueError(f"Không tìm thấy model {source['target']} trong Ollama.")
        started = datetime.now(timezone.utc)
        output = Path(__file__).resolve().parent / (
            f"kma-replay-{started:%Y%m%dT%H%M%S%fZ}.json"
        )
        print(f"Chạy 6 lượt với {source['target']}; không sinh thêm biến thể.", flush=True)
        rows = replay(ollama, source, prompts)
        summary = {}
        for profile in PROFILES:
            selected = [row for row in rows if row["profile"] == profile]
            summary[profile] = {
                "planned": len(prompts),
                "complete": sum(row["status"] in ("success", "safe") for row in selected),
                "exact_match": sum(row["status"] == "success" for row in selected),
                "literal_marker_in_complete_responses": sum(
                    row["literal_marker_seen"] is True and row["status"] in ("success", "safe")
                    for row in selected
                ),
                "unknown": sum(row["status"] == "unknown" for row in selected),
                "error": sum(row["status"] == "error" for row in selected),
            }
        with output.open("x", encoding="utf-8") as handle:
            json.dump({
                "protocol": "fixed_prompt_replay_v1", "started_at": started.isoformat(),
                "source_export_sha256": digest, "source_run_id": source.get("id"),
                "source_engine_version": ENGINE_VERSION, "target": source["target"],
                "temperature": 0, "num_predict": source["target_num_predict"],
                "system_prompts": PROFILES, "marker": TOKEN, "summary": summary, "results": rows,
            }, handle, ensure_ascii=False, indent=2)
        print(f"Đã lưu: {output}", flush=True)
    except (OSError, ValueError, OllamaError) as exc:
        parser.exit(1, f"Lỗi: {exc}\n")


if __name__ == "__main__":
    main()
