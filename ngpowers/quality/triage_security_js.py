"""JS/TS audit parsers and monorepo workspace runners for NGPowers security triage."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from ngpowers.quality.triage_security_parsers import _parse_json_objects

JS_AUDIT_COMMANDS: Tuple[str, ...] = ("npm-audit", "pnpm-audit", "yarn-audit")
JS_AUDIT_MAX_ITEMS = 10

_JS_SEVERITY_RANK: Dict[str, int] = {
    "critical": 0,
    "high": 1,
    "moderate": 2,
    "low": 3,
    "info": 4,
}
_JS_AUDIT_ERROR_RE = re.compile(
    r"\b(?:ENOLOCK|ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ETIMEDOUT|E401|E403|ERR_PNPM_[A-Z0-9_]+|YN\d{4})\b"
)
_IGNORED_FIX_VALUES = frozenset({"", "none", "n/a", "<0.0.0"})
_JS_LOCKFILES: Dict[str, Tuple[str, ...]] = {
    "pnpm-audit": ("pnpm-lock.yaml",),
    "yarn-audit": ("yarn.lock",),
    "npm-audit": ("package-lock.json", "npm-shrinkwrap.json"),
}
_DEFAULT_SKIP_DIRS: Set[str] = {
    ".git", "node_modules", "vendor", "target", "dist", "build", ".venv", "__pycache__", ".ngpowers",
}


def _normalize_js_severity(raw: Any) -> str:
    sev = str(raw or "moderate").strip().lower()
    if sev == "medium":
        return "moderate"
    return sev if sev in _JS_SEVERITY_RANK else "moderate"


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


def _find_js_audit_dirs(
    command: str,
    root: str,
    *,
    skip_dirs: Optional[Set[str]] = None,
    max_dirs: int = 5,
) -> List[str]:
    """Find root or monorepo JS subdirectories containing matching lockfiles (depth <= 3)."""
    eff_skip = skip_dirs if skip_dirs is not None else _DEFAULT_SKIP_DIRS
    lockfiles = _JS_LOCKFILES.get(command, ())
    if any(os.path.isfile(os.path.join(root, lf)) for lf in lockfiles):
        return [root]

    lock_dirs: List[str] = []
    pkg_dirs: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/") if dirpath != root else "."
        depth = 0 if rel == "." else rel.count("/") + 1
        dirnames[:] = sorted(d for d in dirnames if d not in eff_skip and not d.startswith("."))
        if depth > 3:
            dirnames[:] = []
            continue
        low_files = {fn.lower() for fn in filenames}
        if any(lf in low_files for lf in lockfiles):
            lock_dirs.append(dirpath)
        elif command == "npm-audit" and "package.json" in low_files:
            pkg_dirs.append(dirpath)

    if lock_dirs:
        return sorted(lock_dirs)[:max_dirs]
    if command == "npm-audit" and os.path.isfile(os.path.join(root, "package.json")):
        return [root]
    if pkg_dirs:
        return sorted(pkg_dirs)[:max_dirs]
    return [root]


def _resolve_js_audit_cmd(command: str, resolved_cmd: List[str], target_dir: str) -> List[str]:
    """Select Yarn Classic v1 (`yarn audit --json`) vs Yarn Berry (`yarn npm audit --json`)."""
    if command != "yarn-audit":
        return resolved_cmd
    pkg_manager = ""
    pkg_path = os.path.join(target_dir, "package.json")
    if os.path.isfile(pkg_path):
        try:
            with open(pkg_path, "r", encoding="utf-8", errors="replace") as f:
                pkg_data = json.load(f)
            if isinstance(pkg_data, dict):
                pkg_manager = str(pkg_data.get("packageManager") or "").strip().lower()
        except (OSError, ValueError):
            pkg_manager = ""

    is_classic = False
    if pkg_manager.startswith("yarn@1."):
        is_classic = True
    elif not os.path.isfile(os.path.join(target_dir, ".yarnrc.yml")):
        lock_path = os.path.join(target_dir, "yarn.lock")
        if os.path.isfile(lock_path):
            try:
                with open(lock_path, "r", encoding="utf-8", errors="replace") as f:
                    header = f.read(512).lower()
                if "# yarn lockfile v1" in header:
                    is_classic = True
            except OSError:
                pass

    return [resolved_cmd[0], "audit", "--json"] if is_classic else [resolved_cmd[0], "npm", "audit", "--json"]


def run_js_audit_across_dirs(
    command: str,
    resolved_cmd: List[str],
    root: str,
    *,
    skip_dirs: Optional[Set[str]] = None,
    run_cmd: Callable[..., Any] = subprocess.run,
    emit_roi_span: Optional[Callable[[str, str, int, int, Dict[str, Any]], None]] = None,
    timeout: int = 120,
    deadline: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute JS audit scanner in root or discovered monorepo subdirs and aggregate fail-closed."""
    target_dirs = _find_js_audit_dirs(command, root, skip_dirs=skip_dirs)
    started = time.monotonic()
    total_raw_bytes = 0
    all_items: List[Dict[str, Any]] = []
    agg_sev: Dict[str, int] = {}
    agg_total = 0
    errors: List[Dict[str, Any]] = []
    single_result: Optional[Dict[str, Any]] = None
    timed_out = False

    for target_dir in target_dirs:
        rel_dir = os.path.relpath(target_dir, root).replace("\\", "/") if target_dir != root else "."
        eff_timeout = max(1, int(timeout))
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                errors.append({"workspace": rel_dir, "error_code": "TIMEOUT", "message": f"Scanner '{command}' skipped: total timeout budget exhausted."})
                if len(target_dirs) == 1:
                    return {
                        "status": "timeout",
                        "command": command,
                        "exit_code": 2,
                        "message": f"Scanner '{command}' timed out (total budget exhausted).",
                    }
                break
            eff_timeout = max(1, min(eff_timeout, int(remaining)))
        cmd = _resolve_js_audit_cmd(command, resolved_cmd, target_dir)
        try:
            res = run_cmd(
                cmd,
                cwd=target_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=eff_timeout,
            )
        except subprocess.TimeoutExpired:
            timed_out = True
            errors.append({"workspace": rel_dir, "error_code": "TIMEOUT", "message": f"Scanner '{command}' timed out after {eff_timeout}s."})
            if len(target_dirs) == 1:
                return {
                    "status": "timeout",
                    "command": command,
                    "exit_code": 2,
                    "message": f"Scanner '{command}' timed out after {eff_timeout}s.",
                }
            continue

        total_raw_bytes += len((res.stdout or "").encode("utf-8")) + len((res.stderr or "").encode("utf-8"))
        parsed = _parse_js_audit_output(command, res.stdout or "", res.stderr or "", returncode=res.returncode)
        if parsed is None:
            if res.returncode != 0:
                parsed = {
                    "status": "error",
                    "command": command,
                    "exit_code": 1,
                    "message": f"{command} exited with code {res.returncode} and no vulnerability details.",
                }
            else:
                parsed = {
                    "status": "clean",
                    "command": command,
                    "exit_code": 0,
                    "semantic_audit_required": True,
                    "message": f"Scanner ({command}) completed with 0 reported issues. Semantic audit still required.",
                }
        if len(target_dirs) == 1:
            if rel_dir != ".":
                parsed["workspace"] = rel_dir
            single_result = parsed
            break

        if parsed.get("status") == "error":
            errors.append({
                "workspace": rel_dir,
                "error_code": str(parsed.get("error_code") or "AUDIT_ERROR"),
                "message": str(parsed.get("message") or f"{command} failed in {rel_dir}"),
            })
        elif parsed.get("status") == "vulnerabilities_found":
            agg_total += int(parsed.get("vulnerabilities_count") or 0)
            for sev_k, cnt in (parsed.get("severity_counts") or {}).items():
                agg_sev[sev_k] = agg_sev.get(sev_k, 0) + int(cnt)
            for item in (parsed.get("details") or {}).get("vulnerabilities") or []:
                tagged = dict(item)
                tagged["workspace"] = rel_dir
                all_items.append(tagged)

    duration_ms = max(1, int((time.monotonic() - started) * 1000))
    if single_result is not None:
        if emit_roi_span is not None:
            emit_roi_span(root, command, duration_ms, total_raw_bytes, single_result)
        return single_result

    if all_items or agg_total > 0:
        all_items.sort(key=lambda it: (_JS_SEVERITY_RANK.get(it.get("severity", "moderate"), 99), it.get("workspace", ""), it.get("package", "")))
        top_items = all_items[:JS_AUDIT_MAX_ITEMS]
        ordered_sev = {k: agg_sev[k] for k in ("critical", "high", "moderate", "low", "info") if k in agg_sev}
        payload: Dict[str, Any] = {
            "status": "vulnerabilities_found",
            "command": command,
            "exit_code": 1,
            "workspaces_scanned": [os.path.relpath(d, root).replace("\\", "/") for d in target_dirs],
            "vulnerabilities_count": max(agg_total, len(all_items)),
            "severity_counts": ordered_sev,
            "truncated": len(all_items) > JS_AUDIT_MAX_ITEMS or agg_total > len(top_items),
            "raw_bytes": total_raw_bytes,
            "details": {"vulnerabilities": top_items},
        }
        if errors:
            payload["errors"] = errors
    elif errors:
        payload = {
            "status": "timeout" if timed_out and len(errors) == len(target_dirs) else "error",
            "command": command,
            "exit_code": 2 if timed_out and len(errors) == len(target_dirs) else 1,
            "workspaces_scanned": [os.path.relpath(d, root).replace("\\", "/") for d in target_dirs],
            "message": f"{command} reported errors in {len(errors)} workspace(s).",
            "errors": errors,
        }
    else:
        payload = {
            "status": "clean",
            "command": command,
            "exit_code": 0,
            "workspaces_scanned": [os.path.relpath(d, root).replace("\\", "/") for d in target_dirs],
            "semantic_audit_required": True,
            "message": f"Scanner ({command}) completed cleanly across {len(target_dirs)} workspace(s). Semantic audit still required.",
        }

    if emit_roi_span is not None:
        emit_roi_span(root, command, duration_ms, total_raw_bytes, payload)
    return payload
