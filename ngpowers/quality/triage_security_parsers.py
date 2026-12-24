"""Structured JSON/NDJSON parsers and compactors for NGPowers security triage scanners."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

JS_AUDIT_COMMANDS: Tuple[str, ...] = ("npm-audit", "pnpm-audit", "yarn-audit")
JS_AUDIT_MAX_ITEMS = 10
DEFAULT_MAX_FINDINGS = 10
UNRECOGNIZED_JSON_MAX_BYTES = 4096

_JS_SEVERITY_RANK: Dict[str, int] = {
    "critical": 0,
    "high": 1,
    "moderate": 2,
    "low": 3,
    "info": 4,
}
_STD_SEVERITY_RANK: Dict[str, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}
_JS_AUDIT_ERROR_RE = re.compile(
    r"\b(?:ENOLOCK|ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ETIMEDOUT|E401|E403|ERR_PNPM_[A-Z0-9_]+|YN\d{4})\b"
)
_IGNORED_FIX_VALUES = frozenset({"", "none", "n/a", "<0.0.0"})


def _normalize_js_severity(raw: Any) -> str:
    sev = str(raw or "moderate").strip().lower()
    if sev == "medium":
        return "moderate"
    return sev if sev in _JS_SEVERITY_RANK else "moderate"


def _normalize_std_severity(raw: Any) -> str:
    sev = str(raw or "medium").strip().lower()
    if sev in ("critical", "crit"):
        return "critical"
    if sev in ("high", "error", "severe"):
        return "high"
    if sev in ("medium", "moderate", "warning", "warn", "med"):
        return "medium"
    if sev in ("low", "note", "style"):
        return "low"
    if sev in ("info", "informational", "unknown"):
        return "info"
    return "medium"


def _parse_json_objects(stdout: str) -> List[Dict[str, Any]]:
    """Parse a JSON object/array, NDJSON stream, or concatenated multi-line JSON objects into dicts."""
    text = (stdout or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
        return []
    except Exception:
        pass

    decoder = json.JSONDecoder()
    objs: List[Dict[str, Any]] = []
    idx = 0
    length = len(text)
    while idx < length:
        while idx < length and text[idx].isspace():
            idx += 1
        if idx >= length:
            break
        if text[idx] not in "{[":
            next_obj = text.find("{", idx)
            next_arr = text.find("[", idx)
            candidates = [pos for pos in (next_obj, next_arr) if pos != -1]
            if not candidates:
                break
            idx = min(candidates)
            continue
        try:
            item, end_idx = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            next_obj = text.find("{", idx + 1)
            next_arr = text.find("[", idx + 1)
            candidates = [pos for pos in (next_obj, next_arr) if pos != -1]
            if not candidates:
                break
            idx = min(candidates)
            continue
        if isinstance(item, dict):
            objs.append(item)
        elif isinstance(item, list):
            objs.extend(entry for entry in item if isinstance(entry, dict))
        idx = end_idx
    return objs


def _parse_dotnet_vuln_json(
    stdout: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
    """Parse `dotnet list package --vulnerable --include-transitive --format json` output."""
    try:
        data = json.loads(stdout)
    except Exception as exc:
        return [], [], f"Invalid JSON from dotnet list package: {exc}"
    if not isinstance(data, dict):
        return [], [], "Unexpected JSON root from dotnet list package (expected object)."

    vulnerabilities: List[Dict[str, Any]] = []
    error_problems: List[Dict[str, Any]] = []
    for proj in data.get("projects") or []:
        if not isinstance(proj, dict):
            continue
        proj_path = str(proj.get("path") or "")
        for problem in proj.get("problems") or []:
            if isinstance(problem, dict) and str(problem.get("level") or "").strip().lower() == "error":
                error_problems.append({
                    "project": proj_path,
                    "level": str(problem.get("level") or ""),
                    "text": str(problem.get("text") or ""),
                })
        for fw in proj.get("frameworks") or []:
            if not isinstance(fw, dict):
                continue
            fw_name = str(fw.get("framework") or "")
            for key, kind in (("topLevelPackages", "direct"), ("transitivePackages", "transitive")):
                for pkg in fw.get(key) or []:
                    if not isinstance(pkg, dict):
                        continue
                    for vuln in pkg.get("vulnerabilities") or []:
                        if not isinstance(vuln, dict):
                            continue
                        vulnerabilities.append({
                            "project": proj_path,
                            "framework": fw_name,
                            "dependency_kind": kind,
                            "package": str(pkg.get("id") or ""),
                            "resolved_version": str(pkg.get("resolvedVersion") or ""),
                            "severity": str(vuln.get("severity") or ""),
                            "advisory_url": str(vuln.get("advisoryurl") or vuln.get("advisoryUrl") or ""),
                        })
    return vulnerabilities, error_problems, None


def _extract_advisory_from_npm_v7_entry(pkg_name: str, entry: Dict[str, Any]) -> Dict[str, Any]:
    title = ""
    advisory_url = ""
    for via in entry.get("via") or []:
        if isinstance(via, dict):
            if not title and via.get("title"):
                title = str(via.get("title"))
            if not advisory_url and via.get("url"):
                advisory_url = str(via.get("url"))
            if title and advisory_url:
                break
        elif isinstance(via, str) and not title:
            title = f"Transitive via {via}"
    raw_fix = entry.get("fixAvailable", False)
    if isinstance(raw_fix, dict):
        fix_available: Any = f"{raw_fix.get('name', '')}@{raw_fix.get('version', '')}".strip("@") or True
    else:
        fix_available = bool(raw_fix)
    return {
        "package": str(entry.get("name") or pkg_name),
        "severity": _normalize_js_severity(entry.get("severity")),
        "title": title or "Dependency vulnerability",
        "advisory_url": advisory_url,
        "fix_available": fix_available,
        "direct": bool(entry.get("isDirect", False)),
    }


def _extract_advisory_dict_item(adv: Dict[str, Any]) -> Dict[str, Any]:
    findings = adv.get("findings") or []
    direct = False
    if isinstance(findings, list):
        for fd in findings:
            if isinstance(fd, dict) and not fd.get("dev", False):
                paths = fd.get("paths") or []
                if any(">" not in str(p) for p in paths):
                    direct = True
                    break
    rec = str(adv.get("recommendation") or adv.get("patched_versions") or "").strip()
    return {
        "package": str(adv.get("module_name") or adv.get("name") or ""),
        "severity": _normalize_js_severity(adv.get("severity")),
        "title": str(adv.get("title") or "Dependency vulnerability"),
        "advisory_url": str(adv.get("url") or ""),
        "fix_available": rec if rec else False,
        "direct": direct,
    }


def _extract_yarn_berry_fix(children: Dict[str, Any]) -> Any:
    for key in ("Patched Versions", "Recommendation"):
        raw = str(children.get(key) or "").strip()
        if raw and raw.lower() not in _IGNORED_FIX_VALUES:
            return raw
    return False


def _parse_js_audit_output(
    command: str,
    stdout: str,
    stderr: str,
    max_items: int = JS_AUDIT_MAX_ITEMS,
    returncode: int = 1,
) -> Optional[Dict[str, Any]]:
    """Parse and compact npm/pnpm/yarn audit JSON or NDJSON output."""
    objs = _parse_json_objects(stdout)
    items: List[Dict[str, Any]] = []
    meta_counts: Dict[str, int] = {}

    for obj in objs:
        err_obj = obj.get("error")
        if isinstance(err_obj, dict) and (err_obj.get("code") or err_obj.get("summary") or err_obj.get("detail")):
            err_code = str(err_obj.get("code") or "AUDIT_ERROR")
            err_msg = str(err_obj.get("summary") or err_obj.get("detail") or f"{command} failed").strip()
            return {
                "status": "error",
                "command": command,
                "exit_code": 1,
                "error_code": err_code,
                "message": err_msg,
            }

        obj_type = str(obj.get("type") or "")
        if obj_type == "auditAdvisory" and isinstance(obj.get("data"), dict):
            adv = obj["data"].get("advisory")
            if isinstance(adv, dict):
                items.append(_extract_advisory_dict_item(adv))
            continue
        if obj_type == "auditSummary" and isinstance(obj.get("data"), dict):
            vmap = obj["data"].get("vulnerabilities")
            if isinstance(vmap, dict):
                for k, v in vmap.items():
                    if isinstance(v, (int, float)):
                        sev_k = _normalize_js_severity(k)
                        meta_counts[sev_k] = meta_counts.get(sev_k, 0) + int(v)
            continue

        children = obj.get("children")
        if isinstance(children, dict) and ("Severity" in children or "Issue" in children):
            items.append({
                "package": str(obj.get("value") or ""),
                "severity": _normalize_js_severity(children.get("Severity")),
                "title": str(children.get("Issue") or "Dependency vulnerability"),
                "advisory_url": str(children.get("URL") or ""),
                "fix_available": _extract_yarn_berry_fix(children),
                "direct": False,
            })
            continue

        vulns_dict = obj.get("vulnerabilities")
        if isinstance(vulns_dict, dict):
            for pkg_name, entry in vulns_dict.items():
                if isinstance(entry, dict):
                    items.append(_extract_advisory_from_npm_v7_entry(pkg_name, entry))

        adv_dict = obj.get("advisories")
        if isinstance(adv_dict, dict):
            for adv in adv_dict.values():
                if isinstance(adv, dict):
                    items.append(_extract_advisory_dict_item(adv))

        meta = obj.get("metadata")
        if isinstance(meta, dict) and isinstance(meta.get("vulnerabilities"), dict):
            for k, v in meta["vulnerabilities"].items():
                if k == "total":
                    continue
                if isinstance(v, (int, float)):
                    sev_k = _normalize_js_severity(k)
                    meta_counts[sev_k] = max(meta_counts.get(sev_k, 0), int(v))

    if not objs:
        if returncode == 0:
            return None
        raw_output = (stdout or "") + "\n" + (stderr or "")
        lines = [line.strip() for line in raw_output.splitlines() if line.strip()]
        if _JS_AUDIT_ERROR_RE.search(raw_output):
            return {
                "status": "error",
                "command": command,
                "exit_code": 1,
                "message": lines[0] if lines else f"{command} failed with non-JSON error output.",
                "top_findings": lines[:15],
            }
        return {
            "status": "vulnerabilities_found",
            "command": command,
            "exit_code": 1,
            "top_findings": lines[:15],
        }

    computed_counts: Dict[str, int] = {}
    for item in items:
        s = item["severity"]
        computed_counts[s] = computed_counts.get(s, 0) + 1

    severity_counts: Dict[str, int] = {}
    for sev_key in ("critical", "high", "moderate", "low", "info"):
        val = max(computed_counts.get(sev_key, 0), meta_counts.get(sev_key, 0))
        if val > 0:
            severity_counts[sev_key] = val

    total_count = max(len(items), sum(severity_counts.values()))
    if total_count == 0 and not items:
        return None

    items.sort(key=lambda it: (_JS_SEVERITY_RANK.get(it["severity"], 99), it["package"], it["title"]))
    top_items = items[:max_items]
    return {
        "status": "vulnerabilities_found",
        "command": command,
        "exit_code": 1,
        "vulnerabilities_count": total_count,
        "severity_counts": severity_counts,
        "truncated": len(items) > max_items or total_count > len(top_items),
        "raw_bytes": len((stdout or "").encode("utf-8")),
        "details": {"vulnerabilities": top_items},
    }


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _extract_gosec_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        for issue in obj.get("Issues") or []:
            if not isinstance(issue, dict):
                continue
            items.append({
                "rule_id": str(issue.get("rule_id") or ""),
                "severity": _normalize_std_severity(issue.get("severity")),
                "file": str(issue.get("file") or ""),
                "line": _safe_int(issue.get("line")),
                "message": str(issue.get("details") or "")[:240],
            })
    return items


def _govulncheck_reachability(trace: Any) -> str:
    """Classify govulncheck finding reachability tier: symbol > package > module."""
    if not isinstance(trace, list) or not trace:
        return "module"
    has_package = False
    for frame in trace:
        if not isinstance(frame, dict):
            continue
        if frame.get("function") or (isinstance(frame.get("position"), dict) and frame["position"].get("filename")):
            return "symbol"
        if frame.get("package"):
            has_package = True
    return "package" if has_package else "module"


_GOVULNCHECK_TIER_SEVERITY: Dict[str, str] = {
    "symbol": "high",
    "package": "medium",
    "module": "low",
}


def _extract_govulncheck_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    osv_map: Dict[str, Dict[str, Any]] = {}
    raw_findings: List[Dict[str, Any]] = []
    for obj in objs:
        if isinstance(obj.get("osv"), dict) and obj["osv"].get("id"):
            osv_map[str(obj["osv"]["id"])] = obj["osv"]
        if isinstance(obj.get("finding"), dict):
            raw_findings.append(obj["finding"])

    items: List[Dict[str, Any]] = []
    for fnd in raw_findings:
        osv_id = str(fnd.get("osv") or "")
        osv_info = osv_map.get(osv_id, {})
        trace = fnd.get("trace") or []
        reachability = _govulncheck_reachability(trace)
        file_path = ""
        line_num = 0
        pkg_name = ""
        if isinstance(trace, list) and trace and isinstance(trace[0], dict):
            pkg_name = str(trace[0].get("package") or trace[0].get("module") or "")
            pos = trace[0].get("position")
            if isinstance(pos, dict):
                file_path = str(pos.get("filename") or "")
                line_num = _safe_int(pos.get("line"))
        raw_sev = (osv_info.get("database_specific") or {}).get("severity")
        severity = _normalize_std_severity(raw_sev) if raw_sev else _GOVULNCHECK_TIER_SEVERITY[reachability]
        summary = str(osv_info.get("summary") or osv_info.get("details") or "Reachable Go vulnerability")[:240]
        items.append({
            "rule_id": osv_id,
            "severity": severity,
            "reachability": reachability,
            "file": file_path or pkg_name,
            "line": line_num,
            "message": summary,
        })
    return items


def _extract_semgrep_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        for res in obj.get("results") or []:
            if not isinstance(res, dict):
                continue
            extra = res.get("extra") if isinstance(res.get("extra"), dict) else {}
            start = res.get("start") if isinstance(res.get("start"), dict) else {}
            items.append({
                "rule_id": str(res.get("check_id") or ""),
                "severity": _normalize_std_severity(extra.get("severity")),
                "file": str(res.get("path") or ""),
                "line": _safe_int(start.get("line")),
                "message": str(extra.get("message") or "")[:240],
            })
    return items


def _extract_bandit_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        for res in obj.get("results") or []:
            if not isinstance(res, dict):
                continue
            items.append({
                "rule_id": str(res.get("test_id") or ""),
                "severity": _normalize_std_severity(res.get("issue_severity")),
                "file": str(res.get("filename") or ""),
                "line": _safe_int(res.get("line_number")),
                "message": str(res.get("issue_text") or "")[:240],
            })
    return items


def _extract_trivy_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        for target_res in obj.get("Results") or []:
            if not isinstance(target_res, dict):
                continue
            target = str(target_res.get("Target") or "")
            for vuln in target_res.get("Vulnerabilities") or []:
                if not isinstance(vuln, dict):
                    continue
                items.append({
                    "rule_id": str(vuln.get("VulnerabilityID") or ""),
                    "severity": _normalize_std_severity(vuln.get("Severity")),
                    "file": str(vuln.get("PkgName") or target),
                    "line": 0,
                    "message": str(vuln.get("Title") or "")[:240],
                })
            for misc in target_res.get("Misconfigurations") or []:
                if not isinstance(misc, dict):
                    continue
                items.append({
                    "rule_id": str(misc.get("ID") or ""),
                    "severity": _normalize_std_severity(misc.get("Severity")),
                    "file": target,
                    "line": 0,
                    "message": str(misc.get("Title") or "")[:240],
                })
            for sec in target_res.get("Secrets") or []:
                if not isinstance(sec, dict):
                    continue
                # Never include raw Match/Secret values in compacted output.
                items.append({
                    "rule_id": str(sec.get("RuleID") or ""),
                    "severity": _normalize_std_severity(sec.get("Severity") or "high"),
                    "file": target,
                    "line": _safe_int(sec.get("StartLine")),
                    "message": str(sec.get("Title") or "Secret detected")[:240],
                })
    return items


def _extract_osv_scanner_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        for res in obj.get("results") or []:
            if not isinstance(res, dict):
                continue
            for pkg_entry in res.get("packages") or []:
                if not isinstance(pkg_entry, dict):
                    continue
                pkg_meta = pkg_entry.get("package") if isinstance(pkg_entry.get("package"), dict) else {}
                pkg_name = str(pkg_meta.get("name") or "")
                for vuln in pkg_entry.get("vulnerabilities") or []:
                    if not isinstance(vuln, dict):
                        continue
                    db_spec = vuln.get("database_specific") if isinstance(vuln.get("database_specific"), dict) else {}
                    items.append({
                        "rule_id": str(vuln.get("id") or ""),
                        "severity": _normalize_std_severity(db_spec.get("severity") or "high"),
                        "file": pkg_name,
                        "line": 0,
                        "message": str(vuln.get("summary") or "Dependency vulnerability")[:240],
                    })
    return items


def _extract_pip_audit_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        deps = obj.get("dependencies") if isinstance(obj.get("dependencies"), list) else ([obj] if obj.get("vulns") else [])
        for dep in deps:
            if not isinstance(dep, dict):
                continue
            pkg_name = str(dep.get("name") or "")
            for vuln in dep.get("vulns") or []:
                if not isinstance(vuln, dict):
                    continue
                fix_vers = vuln.get("fix_versions") or []
                desc = str(vuln.get("description") or "Python dependency vulnerability")[:200]
                if isinstance(fix_vers, list) and fix_vers:
                    desc = f"{desc} (fix: {', '.join(str(v) for v in fix_vers[:3])})"
                items.append({
                    "rule_id": str(vuln.get("id") or ""),
                    "severity": "high",
                    "file": pkg_name,
                    "line": 0,
                    "message": desc[:240],
                })
    return items


def _extract_cargo_audit_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        vulns_obj = obj.get("vulnerabilities")
        if not isinstance(vulns_obj, dict):
            continue
        for entry in vulns_obj.get("list") or []:
            if not isinstance(entry, dict):
                continue
            adv = entry.get("advisory") if isinstance(entry.get("advisory"), dict) else {}
            pkg = entry.get("package") if isinstance(entry.get("package"), dict) else {}
            items.append({
                "rule_id": str(adv.get("id") or ""),
                "severity": "high",
                "file": str(pkg.get("name") or ""),
                "line": 0,
                "message": str(adv.get("title") or "Rust crate vulnerability")[:240],
            })
    return items


def _extract_gitleaks_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract gitleaks findings strictly WITHOUT `Secret` or `Match` values."""
    items: List[Dict[str, Any]] = []
    for obj in objs:
        if not (obj.get("RuleID") or obj.get("rule_id")):
            continue
        items.append({
            "rule_id": str(obj.get("RuleID") or obj.get("rule_id") or ""),
            "severity": "high",
            "file": str(obj.get("File") or obj.get("file") or ""),
            "line": _safe_int(obj.get("StartLine") or obj.get("line")),
            "message": str(obj.get("Description") or "Secret detected")[:240],
        })
    return items


def _extract_checkov_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        res = obj.get("results")
        if not isinstance(res, dict):
            continue
        for chk in res.get("failed_checks") or []:
            if not isinstance(chk, dict):
                continue
            lr = chk.get("file_line_range") or []
            line_num = _safe_int(lr[0]) if isinstance(lr, list) and lr else 0
            items.append({
                "rule_id": str(chk.get("check_id") or ""),
                "severity": _normalize_std_severity(chk.get("severity") or "medium"),
                "file": str(chk.get("file_path") or ""),
                "line": line_num,
                "message": str(chk.get("check_name") or "")[:240],
            })
    return items


def _extract_hadolint_findings(objs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for obj in objs:
        if not obj.get("code"):
            continue
        items.append({
            "rule_id": str(obj.get("code") or ""),
            "severity": _normalize_std_severity(obj.get("level")),
            "file": str(obj.get("file") or ""),
            "line": _safe_int(obj.get("line")),
            "message": str(obj.get("message") or "")[:240],
        })
    return items


_SCANNER_EXTRACTORS = {
    "gosec": _extract_gosec_findings,
    "govulncheck": _extract_govulncheck_findings,
    "semgrep": _extract_semgrep_findings,
    "bandit": _extract_bandit_findings,
    "trivy": _extract_trivy_findings,
    "osv-scanner": _extract_osv_scanner_findings,
    "pip-audit": _extract_pip_audit_findings,
    "cargo-audit": _extract_cargo_audit_findings,
    "gitleaks": _extract_gitleaks_findings,
    "checkov": _extract_checkov_findings,
    "hadolint": _extract_hadolint_findings,
}


def compact_scanner_output(
    command: str,
    stdout: str,
    stderr: str,
    max_items: int = DEFAULT_MAX_FINDINGS,
    returncode: int = 1,
) -> Optional[Dict[str, Any]]:
    """Parse and compact JSON/NDJSON output for non-JS, non-dotnet security scanners."""
    raw_bytes = len((stdout or "").encode("utf-8"))
    objs = _parse_json_objects(stdout)
    extractor = _SCANNER_EXTRACTORS.get(command)

    if objs and extractor is not None:
        items = extractor(objs)
        if not items:
            if returncode == 0:
                return None
        else:
            severity_counts: Dict[str, int] = {}
            for item in items:
                s = item["severity"]
                severity_counts[s] = severity_counts.get(s, 0) + 1
            ordered_counts = {k: severity_counts[k] for k in ("critical", "high", "medium", "low", "info") if k in severity_counts}
            items.sort(key=lambda it: (_STD_SEVERITY_RANK.get(it["severity"], 99), it["file"], it["line"], it["rule_id"]))
            top_items = items[:max_items]
            return {
                "status": "vulnerabilities_found",
                "command": command,
                "exit_code": 1,
                "vulnerabilities_count": len(items),
                "severity_counts": ordered_counts,
                "truncated": len(items) > max_items,
                "raw_bytes": raw_bytes,
                "details": {"findings": top_items},
            }

    if returncode == 0:
        return None

    if objs:
        if raw_bytes <= UNRECOGNIZED_JSON_MAX_BYTES:
            return {
                "status": "vulnerabilities_found",
                "command": command,
                "exit_code": 1,
                "details": objs[0] if len(objs) == 1 else objs,
            }
        raw_output = (stdout or "") + "\n" + (stderr or "")
        lines = [line.strip() for line in raw_output.splitlines() if line.strip()]
        return {
            "status": "vulnerabilities_found",
            "command": command,
            "exit_code": 1,
            "truncated": True,
            "raw_bytes": raw_bytes,
            "top_findings": lines[:15],
        }

    raw_output = (stdout or "") + "\n" + (stderr or "")
    lines = [line.strip() for line in raw_output.splitlines() if line.strip()]
    return {
        "status": "vulnerabilities_found",
        "command": command,
        "exit_code": 1,
        "top_findings": lines[:15],
    }
