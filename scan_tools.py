"""Opt-in adapters for locally installed Semgrep and Gitleaks, using pinned local rules."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

from supply_chain import finding
from job_control import checkpoint

TOOLS = ("semgrep", "gitleaks")


def tool_status():
    return {tool: "available" if shutil.which(tool) else "tool_unavailable" for tool in TOOLS}


RULES = Path(__file__).resolve().parent / "rules" / "kmai-semgrep.yml"


def external_scan(tool, files):
    checkpoint()
    executable = shutil.which(tool)
    if not executable:
        return {"status": "tool_unavailable", "findings": []}
    executable = str(Path(executable).resolve())
    try:
        with tempfile.TemporaryDirectory(prefix="kmai-scan-") as directory:
            work = Path(directory)
            src, report = work / "src", work / "report.json"
            src.mkdir()
            for name, content in files.items():
                parts = PurePosixPath(name).parts
                if not parts or ".." in parts or PurePosixPath(name).is_absolute() or "\\" in name or ":" in name:
                    continue
                path = src.joinpath(*parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            cmd = ([executable, "scan", "--config", str(RULES), "--json", "--output", str(report),
                    "--metrics", "off", "--disable-version-check", "--no-git-ignore", str(src)]
                   if tool == "semgrep" else [executable, "dir", str(src), "--redact=100", "--report-format",
                                             "json", "--report-path", str(report), "--exit-code", "0"])
            env = {k: v for k, v in os.environ.items() if k.upper() in {
                "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "PYTHONIOENCODING"}}
            env.update(HOME=str(work), USERPROFILE=str(work), XDG_CONFIG_HOME=str(work))
            completed = subprocess.run(cmd, cwd=work, env=env, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, timeout=35, check=False)
            checkpoint()
            if completed.returncode != 0 or not report.is_file() or report.stat().st_size > 3_000_000:
                return {"status": "tool_error", "findings": []}
            data = json.loads(report.read_bytes())
            entries = data.get("results", []) if tool == "semgrep" else data or []
            findings = []
            for row in entries[:200]:
                raw_path = row.get("path") if tool == "semgrep" else row.get("File")
                if not isinstance(raw_path, str):
                    continue
                candidate = Path(raw_path)
                if not candidate.is_absolute():
                    candidate = work / candidate if (work / candidate).is_file() else src / candidate
                try:
                    file = candidate.resolve().relative_to(src.resolve()).as_posix()
                except ValueError:
                    continue
                if file not in files:
                    continue
                line = row.get("start", {}).get("line", 1) if tool == "semgrep" else row.get("StartLine", 1)
                rule = row.get("check_id", "semgrep").rsplit(".", 1)[-1] if tool == "semgrep" else row.get("RuleID", "gitleaks")
                if type(line) is not int or line < 1 or not isinstance(rule, str):
                    continue
                findings.append(finding(tool.upper()+"-"+rule[:140], file, line,
                                        "Mẫu nguy hiểm phát hiện bởi "+tool, "high",
                                        "LLM02" if tool == "gitleaks" else "LLM05"))
            status = "partial" if tool == "semgrep" and data.get("errors") else "completed"
            return {"status": status, "findings": findings, "limited": len(entries) > 200}
    except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired, RecursionError):
        return {"status": "tool_error", "findings": []}
