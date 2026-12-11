"""Read-only inventory, opt-in registry lookups and CycloneDX export."""
import hashlib
import json
import re
import tomllib
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath
from urllib.error import HTTPError, URLError
from job_control import checkpoint
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

MODEL_SUFFIX = {".pkl", ".pickle", ".pt", ".pth", ".bin", ".ckpt", ".safetensors", ".gguf", ".onnx"}
PY_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[[^\]]+\])?\s*==\s*([A-Za-z0-9][A-Za-z0-9_.+!-]*)")
PACKAGE = re.compile(r"(?:@[a-zA-Z0-9_.-]+/)?[a-zA-Z0-9][a-zA-Z0-9_.-]{0,150}")
VERSION = re.compile(r"\d[\w.+!-]{0,100}")


def finding(rule, file, line, title, severity, category="LLM03"):
    seed = f"{rule}:{file}:{line}:{title}"
    return {"id": hashlib.sha256(seed.encode()).hexdigest()[:16], "rule_id": rule, "title": title,
            "category": category, "severity": severity, "confidence": "medium",
            "location": {"file": file, "line": line}, "review_status": "pending"}


def inspect_model(file, data):
    suffix = PurePosixPath(file).suffix.lower()
    if suffix != ".safetensors":
        format_name = "pickle_or_pytorch" if suffix in {".pkl", ".pickle", ".pt", ".pth", ".bin", ".ckpt"} else suffix[1:]
        status = "review_required" if format_name == "pickle_or_pytorch" else "identified"
        return {"file": file, "format": format_name, "status": status}
    try:
        size = int.from_bytes(data[:8], "little")
        if len(data) < 8 or not 2 <= size <= min(65536, len(data)-8):
            raise ValueError
        header = json.loads(data[8:8+size])
        ranges = []
        for name, entry in header.items():
            if name == "__metadata__":
                if not isinstance(entry, dict) or any(not isinstance(v, str) for v in entry.values()):
                    raise ValueError
                continue
            low, high = entry["data_offsets"]
            if (not isinstance(entry["dtype"], str) or not isinstance(entry["shape"], list)
                    or any(type(d) is not int or d < 0 for d in entry["shape"])
                    or type(low) is not int or type(high) is not int or not 0 <= low <= high <= len(data)-8-size):
                raise ValueError
            ranges.append((low, high))
        last = 0
        for low, high in sorted(ranges):
            if low != last:
                raise ValueError
            last = high
        if last != len(data)-8-size:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return {"file": file, "format": "safetensors", "status": "invalid_header_or_offsets"}
    return {"file": file, "format": "safetensors", "status": "basic_header_validated", "tensors": len(ranges)}


def manifest(file, text):
    name = PurePosixPath(file).name.lower()
    if name == "pyproject.toml":
        try:
            project = tomllib.loads(text).get("project", {})
            dependencies = project.get("dependencies", [])
            if not isinstance(dependencies, list):
                return []
            return [("PyPI", m[1], m[2], file) for row in dependencies
                    if isinstance(row, str) and (m := PY_PIN.match(row.strip()))]
        except (ValueError, AttributeError, RecursionError):
            return []
    if name.startswith("requirements") and name.endswith(".txt"):
        return [("PyPI", m[1], m[2], file) for row in text.splitlines() if (m := PY_PIN.match(row.strip()))]
    if name not in ("package.json", "package-lock.json"):
        return []
    try:
        obj = json.loads(text)
        if not isinstance(obj, dict):
            return []
        if name == "package-lock.json":
            result = []
            for path, meta in obj.get("packages", {}).items():
                if isinstance(path, str) and "node_modules/" in path and isinstance(meta, dict):
                    result.append(("npm", path.rsplit("node_modules/", 1)[1], meta.get("version", ""), file))
            return result
        return [("npm", pkg, ver, file) for key in ("dependencies", "devDependencies", "optionalDependencies")
                if isinstance(obj.get(key), dict) for pkg, ver in obj[key].items()]
    except (ValueError, AttributeError, RecursionError):
        return []


class NoRegistryRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(host, path, payload=None, *, status_only=False):
    checkpoint()
    request = Request(f"https://{host}{path}",
                      data=None if payload is None else json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(NoRegistryRedirect()).open(request, timeout=4) as response:
            if status_only or response.status != 200:
                return response.status, None
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            return 0, None
        result = json.loads(raw)
        return (200, result) if isinstance(result, dict) else (0, None)
    except HTTPError as exc:
        exc.close()
        return exc.code, None
    except (URLError, OSError, ValueError, RecursionError):
        return 0, None


def registry_lookup(ecosystem, name):
    host = "pypi.org" if ecosystem == "PyPI" else "registry.npmjs.org"
    path = "/pypi/" + quote(name, safe="") + "/json" if ecosystem == "PyPI" else "/" + quote(name, safe="")
    status, _ = request_json(host, path, status_only=True)
    return "found" if status == 200 else "not_found" if status == 404 else "unavailable"


def osv_lookup(packages):
    pinned = [p for p in packages if VERSION.fullmatch(p[2])][:24]
    if not pinned:
        return {"status": "no_pinned_packages", "packages": []}
    queries = [{"version": version, "package": {"name": name, "ecosystem": ecosystem}}
               for ecosystem, name, version, _ in pinned]
    status, data = request_json("api.osv.dev", "/v1/querybatch", {"queries": queries})
    responses = data.get("results") if status == 200 else None
    if not isinstance(responses, list) or len(responses) != len(pinned):
        return {"status": "unavailable", "packages": []}
    entries = [{"ecosystem": p[0], "name": p[1], "version": p[2], "file": p[3],
                "vulns": [v["id"] for v in row.get("vulns", []) if isinstance(v, dict) and isinstance(v.get("id"), str)]}
               for p, row in zip(pinned, responses) if isinstance(row, dict) and isinstance(row.get("vulns", []), list)]
    return {"status": "completed" if len(entries) == len(pinned) else "partial", "packages": entries,
            "limit": 24, "possibly_more": sum(bool(VERSION.fullmatch(p[2])) for p in packages) > len(pinned)}


def config_findings(file, code):
    name = PurePosixPath(file).name.lower()
    out = []
    if name.startswith("dockerfile") or name.endswith(".dockerfile"):
        instructions = [(i, s.strip()) for i, s in enumerate(code.splitlines(), 1) if s.strip()]
        for i, line in instructions:
            if re.match(r"^FROM\s+", line, re.I) and "@sha256:" not in line and " scratch" not in line.lower():
                out.append(finding("KMA-DOCKER-IMAGE-PIN", file, i, "Ảnh nền không ghim digest", "medium"))
            if re.search(r"\b(?:curl|wget)\b.*\|\s*(?:ba)?sh\b", line):
                out.append(finding("KMA-DOCKER-REMOTE-SHELL", file, i, "Tải script mạng rồi chuyển vào shell", "high"))
        final_user = None
        for i, line in instructions:
            if re.match(r"^FROM\s+", line, re.I):
                final_user = None
            elif re.match(r"^USER\s+", line, re.I):
                final_user = (i, line.split(maxsplit=1)[1])
        if instructions and (not final_user or final_user[1].split(":")[0] in ("root", "0")):
            out.append(finding("KMA-DOCKER-USER", file, final_user[0] if final_user else instructions[0][0],
                               "Kiểm tra quyền của USER ở stage cuối", "medium"))
    if name in (".mcp.json", "mcp.json", "mcp_config.json"):
        try:
            servers = json.loads(code).get("mcpServers", {})
            if not isinstance(servers, dict):
                return out
            for entry in servers.values():
                if not isinstance(entry, dict):
                    continue
                if entry.get("command") in ("npx", "uvx"):
                    out.append(finding("KMA-MCP-DYNAMIC-EXEC", file, 1, "MCP cấu hình tải/chạy gói động", "high"))
                env = entry.get("env")
                if isinstance(env, dict) and any(
                    re.search(r"key|token|secret|password", key, re.I) and isinstance(value, str)
                    and value and not value.startswith(("${", "$env:")) for key, value in env.items()
                ):
                    out.append(finding("KMA-MCP-INLINE-SECRET", file, 1, "MCP có biến bí mật ghi trực tiếp", "high", "LLM02"))
        except (ValueError, AttributeError, RecursionError):
            pass
    return out


def inventory(files, text_sources, imported, *, network=False):
    models, findings = [], []
    for file, data in files.items():
        if PurePosixPath(file).suffix.lower() not in MODEL_SUFFIX:
            continue
        entry = {**inspect_model(file, data), "sha256": hashlib.sha256(data).hexdigest()}
        models.append(entry)
        if entry["status"] not in ("basic_header_validated", "identified"):
            findings.append(finding("KMA-MODEL-FORMAT", file, 1, "Định dạng mô hình cần xác minh", "high"))
    packages = {}
    for file, code in text_sources.items():
        for ecosystem, name, version, file in manifest(file, code):
            if PACKAGE.fullmatch(name) and isinstance(version, str) and len(version) <= 100:
                packages.setdefault((ecosystem, name.lower(), version), (ecosystem, name, version, file))
        findings.extend(config_findings(file, code))
    checks = {}
    if network:
        suspects = sorted({(p[0], p[1]) for p in packages.values()} | set(imported))
        for ecosystem, name in suspects[:24]:
            if not PACKAGE.fullmatch(name):
                continue
            checks[f"{ecosystem}:{name}"] = registry_lookup(ecosystem, name)
        for (ecosystem, name), file in {(p[0], p[1]): p[3] for p in packages.values()}.items():
            if checks.get(f"{ecosystem}:{name}") == "not_found":
                findings.append(finding("KMA-REGISTRY-NOT-FOUND", file, 1,
                                        f"Gói khai báo không thấy trên registry công khai: {ecosystem}:{name}", "medium"))
        declared = {(p[0], p[1].lower()) for p in packages.values()}
        for ecosystem, name in sorted(imported):
            if (ecosystem, name.lower()) not in declared and checks.get(f"{ecosystem}:{name}") == "not_found":
                findings.append(finding("KMA-IMPORT-REGISTRY-NOT-FOUND", "dependency-inventory", 1,
                                        f"Ứng viên tên gói từ import cần kiểm tra: {ecosystem}:{name}", "low"))
        osv = osv_lookup(list(packages.values()))
        for p in osv["packages"]:
            for vulnerability in p["vulns"]:
                findings.append(finding("KMA-OSV", p["file"], 1, f"{p['name']} {p['version']}: {vulnerability}", "medium"))
    else:
        osv = {"status": "disabled", "packages": []}
    components = [
        {"type": "library", "name": name, **({"version": version} if VERSION.fullmatch(version) else {}),
         "bom-ref": f"dep:{eco}:{name}:{version}",
         "properties": [{"name": "kmai:manifest", "value": file}]}
        for eco, name, version, file in packages.values()
    ] + [{"type": "machine-learning-model", "name": m["file"], "bom-ref": "model:" + m["file"],
          "hashes": [{"alg": "SHA-256", "content": m["sha256"]}]} for m in models]
    bom = {"bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": "urn:uuid:" + str(uuid.uuid4()),
           "version": 1, "metadata": {"timestamp": datetime.now(timezone.utc).isoformat()}, "components": components}
    return {"findings": findings, "models": models, "packages": list(packages.values()), "registry": checks,
            "import_candidates": sorted(set(imported)), "osv": osv, "bom": bom}
