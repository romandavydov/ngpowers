#!/usr/bin/env python3
"""
security_surface_mapper.py - Zero-Dependency Attack Surface, Differential Regression & Coverage Ledger Builder.
Inspired by Cloudflare security-audit-skill (coverage-ledger.json) and Trail of Bits (audit-context-building &
differential-review). Deterministically maps:
1. Entrypoints / Routes (HTTP, gRPC, Next.js API/Server Actions, MCP tools, CLI)
2. Auth & Trust Boundaries (middleware, JWT/OIDC/session, RBAC/ABAC/ownership)
3. Dangerous Sinks (SQL/ORM, outbound HTTP/SSRF, shell/exec, filesystem, deser, crypto, LLM/MCP, concurrency/tx)
4. Removed Security Controls in `git diff` (deleted auth/validation/timeout/error-check lines!)
5. Outputs machine-readable `attack_surface.json` and `coverage_ledger.json` that the CISO auditor MUST close.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    bootstrap_framework_paths,
    ensure_within_root,
    get_project_root,
    get_security_config,
    get_target_branch,
)

bootstrap_framework_paths()

IGNORED_DIRS: Set[str] = {
    ".git", "node_modules", "vendor", "__pycache__", "dist", "build",
    ".next", ".turbo", ".venv", "venv", "target", "bin", "obj", "coverage", "scratch",
} | set(AGENT_ENV_DIRS)

SCANNABLE_EXTS: Set[str] = {
    ".go", ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".cs", ".sql", ".sh", ".bash", ".yaml", ".yml", ".tf", ".dockerfile", ".json",
}

SURFACE_PATTERNS: Dict[str, List[Tuple[str, re.Pattern]]] = {
    "entrypoints": [
        ("http_route", re.compile(r"\b(?:HandleFunc|Handle|GET|POST|PUT|PATCH|DELETE|router\.(?:get|post|put|patch|delete|use)|app\.(?:get|post|put|patch|delete|route)|@(?:app|router)\.(?:get|post|put|delete|patch)|\[Http(?:Get|Post|Put|Delete|Patch)|Map(?:Get|Post|Put|Delete))\b")),
        ("nextjs_action", re.compile(r'["\']use server["\']|\bexport\s+async\s+function\s+(?:GET|POST|PUT|PATCH|DELETE)\b')),
        ("grpc_handler", re.compile(r"\bRegister\w+Server\b|gRPC|proto\.")),
        ("mcp_tool", re.compile(r"@mcp\.tool\b|registerTool\b|mcpServers\b")),
    ],
    "auth_boundaries": [
        ("auth_middleware", re.compile(r"(?i)\b(?:auth_?middleware|require_?auth|jwt|oauth|oidc|bearer|session|rbac|abac|authorize|permission|is_admin|current_user|tenant_id|owner_id)\b")),
    ],
    "sinks": [
        ("sql_sink", re.compile(r"(?i)\b(?:SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|QueryContext|QueryRow|ExecContext|raw_sql|execute\(|cursor\.execute|Raw\(|FromSqlRaw)\b")),
        ("outbound_http_ssrf", re.compile(r"\b(?:http\.(?:Get|Post|NewRequest|Client)|fetch\(|axios\.|requests\.(?:get|post|request)|urllib\.request|reqwest::|HttpClient)\b")),
        ("command_exec", re.compile(r"\b(?:exec\.Command|subprocess\.(?:run|Popen|call)|os\.system|child_process|Process\.Start|Command::new)\b")),
        ("filesystem_path", re.compile(r"\b(?:os\.Open|os\.ReadFile|os\.WriteFile|filepath\.Join|os\.path\.join|fs\.(?:readFile|writeFile|createReadStream)|File\.(?:ReadAll|Open)|open\()\b")),
        ("deserialization", re.compile(r"\b(?:pickle\.loads|yaml\.(?:load|unsafe_load)|gob\.NewDecoder|BinaryFormatter|JSON\.parse|unmarshal|Unmarshal)\b")),
        ("crypto_secrets", re.compile(r"(?i)\b(?:argon2|bcrypt|hmac|aes|chacha|tls\.Config|x509|crypto/rand|secrets\.|randomBytes|jwt\.Parse)\b")),
        ("concurrency_tx", re.compile(r"\b(?:BeginTx|SELECT\s+.+\s+FOR\s+UPDATE|sync\.(?:Mutex|RWMutex)|go\s+func|tokio::spawn|lock\s*\(|TransactionScope)\b")),
        ("ai_llm_sink", re.compile(r"(?i)\b(?:openai|anthropic|gemini|system_prompt|chat\.completions|messages\.create|prompt_template|tool_call)\b")),
    ],
}

RE_REMOVED_CONTROL = re.compile(
    r"(?i)(?:auth|authorize|permission|role|tenant_?id|owner_?id|user_?id|\bjwt\b|verify|validate|sanitize|escape|\bcsrf\b|rate_?limit|timeout|WithTimeout|MaxBytesReader|if\s+err\s*!=\s*nil|\bguard\b|allowlist|whitelist)"
)


def _resolve_ext(filename: str) -> str:
    low = filename.lower()
    if low == "dockerfile" or low.startswith("dockerfile."):
        return ".dockerfile"
    return os.path.splitext(low)[1]


def _is_test_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lower()
    base = os.path.basename(norm)
    return (
        "/tests/" in f"/{norm}"
        or "/__tests__/" in f"/{norm}"
        or base.startswith("test_")
        or base == "tests.rs"
        or base.endswith(("_test.go", "_test.py", "_test.rs", "_tests.rs"))
        or ".spec." in base
        or ".test." in base
    )


def _get_git_diff_files_and_removals(project_root: str, base_ref: str) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Collects changed files and removed security-sensitive control lines from git diff."""
    changed: List[str] = []
    removed_controls: List[Dict[str, Any]] = []
    if not os.path.exists(os.path.join(project_root, ".git")):
        return changed, removed_controls

    # Try diff against base_ref, fallback to working tree + staged diff
    diff_cmds = [
        ["git", "diff", "--unified=0", f"{base_ref}...HEAD"],
        ["git", "diff", "--unified=0", "HEAD"],
        ["git", "diff", "--cached", "--unified=0"],
    ]
    combined_diff = ""
    for cmd in diff_cmds:
        try:
            res = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            if res.returncode == 0 and res.stdout.strip():
                combined_diff += "\n" + res.stdout
        except Exception:
            continue

    curr_file = ""
    curr_old_line = 0
    seen_files: Set[str] = set()
    for raw_ln in combined_diff.splitlines():
        if raw_ln.startswith("+++ b/"):
            curr_file = raw_ln[6:].strip().replace("\\", "/")
            if curr_file and curr_file != "/dev/null" and curr_file not in seen_files:
                seen_files.add(curr_file)
                changed.append(curr_file)
        elif raw_ln.startswith("@@ "):
            m = re.search(r"-(\d+)", raw_ln)
            curr_old_line = int(m.group(1)) if m else 0
        elif raw_ln.startswith("-") and not raw_ln.startswith("---"):
            code = raw_ln[1:].strip()
            if curr_file and not _is_test_path(curr_file) and code and not code.startswith(("//", "#", "/*", "*")):
                if RE_REMOVED_CONTROL.search(code):
                    removed_controls.append({
                        "file": curr_file,
                        "approx_line": curr_old_line,
                        "removed_line": code[:160],
                        "risk": "Removed security/auth/validation/error-handling control in diff (verify no regression!)",
                    })
            curr_old_line += 1

    # Include untracked non-ignored files
    try:
        untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            cwd=project_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if untracked.returncode == 0:
            for ln in untracked.stdout.splitlines():
                rel = ln.strip().replace("\\", "/")
                if rel and rel not in seen_files:
                    seen_files.add(rel)
                    changed.append(rel)
    except Exception:
        pass

    return changed, removed_controls[:40]


def _classify_file_surface(full_path: str, rel_path: str) -> Optional[Dict[str, Any]]:
    try:
        if os.path.getsize(full_path) > 512_000:
            return None
        with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.read().splitlines()
    except OSError:
        return None

    hits: Dict[str, List[Dict[str, Any]]] = {"entrypoints": [], "auth_boundaries": [], "sinks": []}
    tags: Set[str] = set()

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith(("//", "#", "/*", "*")):
            continue
        for bucket, pat_list in SURFACE_PATTERNS.items():
            for tag, regex in pat_list:
                if regex.search(stripped):
                    tags.add(tag)
                    if len(hits[bucket]) < 8:
                        hits[bucket].append({"line": idx, "tag": tag, "snippet": stripped[:110]})
                    break

    is_iac = _resolve_ext(os.path.basename(rel_path)) in (".dockerfile", ".tf") or ".github/workflows" in rel_path.lower()
    if is_iac:
        tags.add("iac_cicd")

    if not tags:
        return None

    has_entry = bool(hits["entrypoints"])
    has_auth = bool(hits["auth_boundaries"])
    has_sink = bool(hits["sinks"])
    if (has_entry and (has_sink or has_auth)) or any(t in tags for t in ("sql_sink", "command_exec", "outbound_http_ssrf", "mcp_tool", "ai_llm_sink")):
        risk_tier = "high_risk"
    elif has_entry or has_auth or has_sink or is_iac:
        risk_tier = "medium_risk"
    else:
        risk_tier = "low_risk"

    recommended_hunters: List[str] = []
    if has_entry or has_auth or "sql_sink" in tags:
        recommended_hunters.append("hunter_a_authz_idor")
    if any(t in tags for t in ("sql_sink", "outbound_http_ssrf", "command_exec", "filesystem_path", "deserialization")):
        recommended_hunters.append("hunter_b_taint_injection")
    if has_entry or "concurrency_tx" in tags or "sql_sink" in tags:
        recommended_hunters.append("hunter_c_business_logic_race")
    if is_iac or any(t in tags for t in ("crypto_secrets", "mcp_tool", "ai_llm_sink")):
        recommended_hunters.append("hunter_d_supply_iac_ai")
    if not recommended_hunters:
        recommended_hunters.append("hunter_a_authz_idor")

    return {
        "file": rel_path,
        "risk_tier": risk_tier,
        "tags": sorted(tags),
        "recommended_hunters": recommended_hunters,
        "entrypoints": hits["entrypoints"],
        "auth_boundaries": hits["auth_boundaries"],
        "sinks": hits["sinks"],
        "line_count": len(lines),
    }


_DEFAULT_HIGH_RISK_PATH_PATTERNS = (
    "auth", "iam", "rbac", "oauth", "jwt", "crypto", "secret", "token",
    "sql", "migration", "k8s", "helm", "terraform", "dockerfile",
    ".github/workflows", "trading", "order", "execution", "wallet",
    "payment", "billing", "exchange", "mcp", "gateway", "middleware",
)


def assess_diff_risk(
    diff_files: List[str],
    units: List[Dict[str, Any]],
    removed_controls: List[Dict[str, Any]],
    scan_mode: str = "differential",
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Classify risk profile and recommended CISO strictness for the current diff."""
    sec_cfg = get_security_config(project_root) if project_root else {}
    raw_patterns = (sec_cfg or {}).get("high_risk_path_patterns") or list(_DEFAULT_HIGH_RISK_PATH_PATTERNS)
    patterns = [str(p).strip().lower() for p in raw_patterns if str(p).strip()]

    high_risk_paths_touched: Set[str] = set()
    for rel_p in diff_files:
        norm = str(rel_p or "").replace("\\", "/").lower()
        if not norm or _is_test_path(norm):
            continue
        if any(pat in norm for pat in patterns):
            high_risk_paths_touched.add(str(rel_p).replace("\\", "/"))

    has_high_unit = any(u.get("risk_tier") == "high_risk" for u in units)
    reasons: List[str] = []
    if scan_mode == "full_repo":
        reasons.append("full_repo_scan")
    if removed_controls:
        reasons.append(f"removed_security_controls({len(removed_controls)})")
    if has_high_unit:
        reasons.append("high_risk_surface_units")
    if high_risk_paths_touched:
        reasons.append(f"high_risk_paths({len(high_risk_paths_touched)})")

    if reasons:
        risk_profile = "high"
        recommended_strictness = "maximum"
    elif units:
        risk_profile = "standard"
        recommended_strictness = "balanced"
        reasons.append(f"medium_or_low_surface_units({len(units)})")
    else:
        risk_profile = "low"
        recommended_strictness = "minimal"
        reasons.append("no_attack_surface_or_sensitive_paths_touched")

    return {
        "risk_profile": risk_profile,
        "recommended_strictness": recommended_strictness,
        "risk_reasons": reasons,
        "high_risk_paths_touched": sorted(high_risk_paths_touched),
    }


def build_security_surface(
    project_root: Optional[str] = None,
    base_ref: str = "",
    full_repo: bool = False,
    diff_only: bool = False,
    include_tests: bool = False,
    output_dir: str = "",
) -> Dict[str, Any]:
    """Maps attack surface, differential regressions, and generates deterministic coverage_ledger.json."""
    root = os.path.abspath(project_root or get_project_root())
    eff_base = base_ref or get_target_branch(root) or "main"

    diff_files, removed_controls = _get_git_diff_files_and_removals(root, eff_base)
    if full_repo:
        scan_mode = "full_repo"
    elif diff_only:
        scan_mode = "differential"
    else:
        scan_mode = "differential" if diff_files else "full_repo"

    candidate_rels: List[str] = []
    if scan_mode == "differential":
        candidate_rels = diff_files
    else:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
            for fn in sorted(filenames):
                full_p = os.path.join(dirpath, fn)
                rel_p = _safe_rel_or_abs(full_p, root)
                candidate_rels.append(rel_p)

    units: List[Dict[str, Any]] = []
    for rel_p in sorted(set(candidate_rels)):
        if not include_tests and _is_test_path(rel_p):
            continue
        ext = _resolve_ext(os.path.basename(rel_p))
        if ext not in SCANNABLE_EXTS:
            continue
        full_p = os.path.join(root, rel_p)
        if not os.path.isfile(full_p):
            continue
        unit = _classify_file_surface(full_p, rel_p)
        if unit:
            units.append(unit)

    # Sort high_risk first
    tier_rank = {"high_risk": 0, "medium_risk": 1, "low_risk": 2}
    units.sort(key=lambda u: (tier_rank.get(u["risk_tier"], 3), u["file"]))

    ledger_entries = [
        {
            "unit_id": f"UNIT-{idx:03d}",
            "file": u["file"],
            "risk_tier": u["risk_tier"],
            "tags": u["tags"],
            "required_hunters": u["recommended_hunters"],
            "status": "pending",
        }
        for idx, u in enumerate(units, start=1)
    ]

    risk_meta = assess_diff_risk(
        diff_files=diff_files,
        units=units,
        removed_controls=removed_controls,
        scan_mode=scan_mode,
        project_root=root,
    )

    summary = {
        "scan_mode": scan_mode,
        "base_ref": eff_base,
        "total_units": len(units),
        "high_risk_count": sum(1 for u in units if u["risk_tier"] == "high_risk"),
        "medium_risk_count": sum(1 for u in units if u["risk_tier"] == "medium_risk"),
        "removed_security_controls_count": len(removed_controls),
        "risk_profile": risk_meta["risk_profile"],
        "recommended_strictness": risk_meta["recommended_strictness"],
        "risk_reasons": risk_meta["risk_reasons"],
        "high_risk_paths_touched": risk_meta["high_risk_paths_touched"],
    }

    surface_payload = {
        "project_root": root,
        "summary": summary,
        "removed_security_controls": removed_controls,
        "attack_surface": units,
        "coverage_ledger": ledger_entries,
    }

    if output_dir:
        out_abs = ensure_within_root(root, output_dir, label="output_dir") if not os.path.isabs(output_dir) else output_dir
        os.makedirs(out_abs, exist_ok=True)
        surf_path = os.path.join(out_abs, "attack_surface.json")
        ledg_path = os.path.join(out_abs, "coverage_ledger.json")
        with open(surf_path, "w", encoding="utf-8") as f:
            json.dump(surface_payload, f, indent=2, ensure_ascii=False)
        with open(ledg_path, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "units": ledger_entries}, f, indent=2, ensure_ascii=False)
        surface_payload["written_files"] = {
            "attack_surface": _safe_rel_or_abs(surf_path, root),
            "coverage_ledger": _safe_rel_or_abs(ledg_path, root),
        }

    return surface_payload


def _safe_rel_or_abs(path: str, root: str) -> str:
    """Return POSIX relative path to root, falling back to absolute path across drives."""
    try:
        return os.path.relpath(path, root).replace("\\", "/")
    except ValueError:
        return os.path.abspath(path).replace("\\", "/")


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Security Attack Surface & Coverage Ledger Mapper")
    parser.add_argument("--dir", "--project-root", "--root", dest="dir", default=None, help="Target project root")
    parser.add_argument("--base", default="", help="Git base ref for differential surface mapping")
    parser.add_argument("--full", action="store_true", help="Force full repository scan instead of git diff")
    parser.add_argument("--diff", "--changed-only", dest="diff_only", action="store_true", default=False, help="Strictly scan only git-changed files without falling back to full repo")
    parser.add_argument("--include-tests", action="store_true", help="Include test files in surface map")
    parser.add_argument("--output-dir", default="", help="Optional directory to persist attack_surface.json & coverage_ledger.json")
    parser.add_argument("--json", action="store_true", help="Output JSON (default)")
    args = parser.parse_args()

    res = build_security_surface(
        project_root=args.dir,
        base_ref=args.base,
        full_repo=args.full,
        diff_only=args.diff_only,
        include_tests=args.include_tests,
        output_dir=args.output_dir,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
