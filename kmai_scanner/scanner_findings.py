"""Normalize and reconcile findings from all scanner stages."""
from pathlib import PurePosixPath


def annotate_source_context(findings):
    """Label paths without changing finding severity or suppressing security evidence."""
    for item in findings:
        path = PurePosixPath(item["location"]["file"].replace("\\", "/").lower())
        directories = set(path.parts[:-1])
        name = path.name
        if (directories & {"test", "tests", "__tests__", "fixtures"} or
                name.startswith("test_") or name.endswith("_test.py") or
                name.split(".")[-2:-1] in (["test"], ["spec"])):
            item["source_context"] = "test"
        elif directories & {"sample", "samples", "example", "examples"}:
            item["source_context"] = "example"
    return findings



# KMAI: scanner evidence context
def remove_unknown_execution_duplicates(findings):
    def site(item):
        location = item["location"]
        return location["file"], location["line"], item.get("sink_column")

    resolved = {site(item) for item in findings
                if item["rule_id"] == "KMA-INTERFILE-TAINT"
                and isinstance(item.get("source"), dict)
                and item.get("sink_column") is not None}
    return [item for item in findings if not (
        item["rule_id"] in {"KMA-SEC-LLM05-EXEC", "KMA-PY-DYNAMIC-EXEC"} and item["confidence"] == "low"
        and not item.get("taint_path", [])[:-1] and site(item) in resolved)]


def remove_agent_sink_duplicates(findings):
    """Keep the strongest evidence per rule and location for supported agent sinks."""
    merged, out = {}, []
    for item in findings:
        if item["rule_id"] not in {"KMA-AI-URL-TAINT", "KMA-AI-TOOL-DISPATCH"}:
            out.append(item)
            continue
        loc = item["location"]
        key = (item["rule_id"], loc["file"], loc["line"])
        if key not in merged or item["confidence"] == "high":
            merged[key] = item
    return [*out, *merged.values()]
