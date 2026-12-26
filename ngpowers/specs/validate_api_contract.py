#!/usr/bin/env python3
"""
validate_api_contract.py - OpenAPI, Protobuf & GraphQL Contract Diff Gate, Route Validator, and Mock Generator.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from ngpowers.core.config import get_project_root
from ngpowers.specs.api_contract_diff import (
    _skipped_diff_result,
    aggregate_contract_diff_targets,
)
from ngpowers.specs.api_contract_mock import (
    _extract_openapi_mock,
    _resolve_openapi_ref,
    _synthesize_schema_sample,
    generate_mock_response,
)
from ngpowers.specs.api_contract_routes import (
    _IGNORED_CONTRACT_DIRS,
    _method_matches,
    _mock_route_matches,
    _nextjs_route_from_relpath,
    _normalize_route_path,
    _routes_match,
    find_api_specs,
    parse_openapi_routes,
    scan_actual_code_routes,
    validate_api_contracts,
)

__all__ = [
    "_IGNORED_CONTRACT_DIRS",
    "_extract_openapi_mock",
    "_method_matches",
    "_mock_route_matches",
    "_nextjs_route_from_relpath",
    "_normalize_route_path",
    "_resolve_openapi_ref",
    "_routes_match",
    "_synthesize_schema_sample",
    "find_api_specs",
    "generate_mock_response",
    "parse_openapi_routes",
    "scan_actual_code_routes",
    "validate_api_contracts",
    "validate_contract_diff",
    "validate_contract_diff_for_targets",
    "main",
]

_SAFE_GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/@~^][A-Za-z0-9._/@~^-]*$")


def _sanitize_git_ref(ref: str, fallback: str = "main") -> str:
    """Validate git ref against flag/argument injection and unsafe characters."""
    cand = str(ref or "").strip()
    if (
        not cand
        or cand.startswith("-")
        or ".." in cand
        or "#" in cand
        or any(ch.isspace() or ord(ch) < 32 for ch in cand)
        or not _SAFE_GIT_REF_RE.fullmatch(cand)
    ):
        return fallback
    return cand


def _is_contract_file_path(rel_posix: str) -> bool:
    low = rel_posix.replace("\\", "/").lower()
    fn = os.path.basename(low)
    ext = os.path.splitext(fn)[1]
    if ext in (".proto", ".graphql", ".gql"):
        return True
    if ext in (".yaml", ".yml", ".json") and any(
        kw in fn for kw in ("openapi", "swagger", "api_spec", "contract")
    ):
        return True
    return False


def _extract_contract_symbols_from_lines(rel_posix: str, lines: list[str]) -> list[str]:
    ext = os.path.splitext(rel_posix)[1].lower()
    symbols: list[str] = []
    seen: set[str] = set()
    re_openapi_path = re.compile(r'^\s*["\']?(/[^\s"\':]+)["\']?\s*:')
    re_proto_rpc = re.compile(r"^\s*rpc\s+([A-Za-z_]\w*)\s*\(")
    re_gql_field = re.compile(r"^\s*([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*:\s*[\[\w]")

    for raw in lines:
        line = raw.rstrip("\r\n")
        sym = None
        if ext in (".yaml", ".yml", ".json"):
            m = re_openapi_path.match(line)
            if m:
                sym = m.group(1)
        elif ext == ".proto":
            m = re_proto_rpc.match(line)
            if m:
                sym = m.group(1)
        elif ext in (".graphql", ".gql"):
            stripped = line.strip()
            if not stripped.startswith(("#", "type ", "input ", "enum ", "interface ", "union ", "scalar ", "schema ")):
                m = re_gql_field.match(line)
                if m:
                    sym = m.group(1)
        if sym and sym not in seen:
            seen.add(sym)
            symbols.append(sym)
    return symbols


def _collect_test_corpus(project_root: str) -> str:
    roots = []
    for sub in ("tests", "services", "apps", "web"):
        cand = os.path.join(project_root, sub)
        if os.path.isdir(cand):
            roots.append(cand)
    try:
        from ngpowers.core.config import get_external_test_roots

        for ext_entry in get_external_test_roots(project_root):
            p = ext_entry.get("abs_path")
            if p and os.path.exists(p):
                roots.append(p)
    except Exception:
        pass

    test_exts = (".py", ".go", ".ts", ".tsx", ".js", ".jsx", ".rs", ".cs")
    chunks: list[str] = []
    seen: set[str] = set()
    for r in roots:
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if d not in _IGNORED_CONTRACT_DIRS]
            for fn in filenames:
                low = fn.lower()
                if not low.endswith(test_exts):
                    continue
                if "test" in low or "spec" in low or "/tests/" in dirpath.replace("\\", "/").lower():
                    abs_f = os.path.abspath(os.path.join(dirpath, fn))
                    norm = os.path.normcase(abs_f)
                    if norm in seen:
                        continue
                    seen.add(norm)
                    try:
                        with open(abs_f, "r", encoding="utf-8", errors="ignore") as f:
                            chunks.append(f.read())
                    except OSError:
                        pass
    return "\n".join(chunks)


def _collect_changed_contract_lines(root: str, eff_base: str) -> dict[str, list[str]]:
    changed_lines_by_file: dict[str, list[str]] = {}
    diff_cmds = (
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", f"{eff_base}...HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "--cached"],
    )
    for cmd in diff_cmds:
        try:
            cp = subprocess.run(
                cmd,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                shell=False,
            )
            if cp.returncode == 0 and cp.stdout:
                curr = None
                for ln in cp.stdout.splitlines():
                    if ln.startswith("+++ b/"):
                        cand = ln[6:].strip().replace("\\", "/")
                        curr = cand if _is_contract_file_path(cand) else None
                    elif ln.startswith("+++ /dev/null"):
                        curr = None
                    elif curr and ln.startswith("+") and not ln.startswith("+++"):
                        changed_lines_by_file.setdefault(curr, []).append(ln[1:])
        except Exception:
            continue

    try:
        untracked = subprocess.run(
            ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            shell=False,
        )
        if untracked.returncode == 0 and untracked.stdout:
            for raw in untracked.stdout.splitlines():
                rel = raw.strip().replace("\\", "/")
                if rel and _is_contract_file_path(rel):
                    abs_f = os.path.join(root, rel)
                    if os.path.isfile(abs_f):
                        with open(abs_f, "r", encoding="utf-8", errors="ignore") as f:
                            changed_lines_by_file.setdefault(rel, []).extend(f.read().splitlines())
    except Exception:
        pass

    return changed_lines_by_file


def _run_oasdiff_breaking(
    root: str,
    eff_base: str,
    changed_contracts: list[str],
    oasdiff_bin: str,
) -> list[str]:
    breaking_changes: list[str] = []
    use_base_ref = eff_base
    chk_base = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", eff_base],
        cwd=root,
        capture_output=True,
        text=True,
        shell=False,
    )
    if chk_base.returncode != 0:
        use_base_ref = "HEAD"
    else:
        diff_branch = subprocess.run(
            ["git", "diff", "--quiet", f"{eff_base}..HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            shell=False,
        )
        if diff_branch.returncode == 0:
            use_base_ref = "HEAD"

    with tempfile.TemporaryDirectory(prefix="ngp_oasdiff_") as tmp_dir:
        for rel in changed_contracts:
            if os.path.splitext(rel)[1].lower() not in (".yaml", ".yml", ".json"):
                continue
            if rel.startswith("-") or ".." in rel.split("/"):
                continue
            head_abs = os.path.join(root, rel)
            if not os.path.isfile(head_abs):
                continue
            show_cp = subprocess.run(
                ["git", "show", f"{use_base_ref}:{rel}"],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                shell=False,
            )
            if show_cp.returncode != 0 or not show_cp.stdout.strip():
                continue
            base_tmp = os.path.join(tmp_dir, os.path.basename(rel))
            with open(base_tmp, "w", encoding="utf-8") as bf:
                bf.write(show_cp.stdout)
            oas_cp = subprocess.run(
                [oasdiff_bin, "breaking", base_tmp, head_abs],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                shell=False,
            )
            if oas_cp.returncode != 0:
                msg = (oas_cp.stdout or oas_cp.stderr or "").strip() or f"oasdiff breaking failed on {rel}"
                breaking_changes.append(msg)
    return breaking_changes


def _run_buf_checks(
    root: str,
    eff_base: str,
    changed_contracts: list[str],
    buf_bin: str,
) -> tuple[list[str], list[str]]:
    lint_errors: list[str] = []
    breaking_changes: list[str] = []
    changed_protos = [
        rel
        for rel in changed_contracts
        if rel.lower().endswith(".proto") and not rel.startswith("-") and ".." not in rel.split("/")
    ]
    lint_cmd = [buf_bin, "lint"]
    for rel in changed_protos:
        lint_cmd.extend(["--path", rel])
    l_cp = subprocess.run(
        lint_cmd,
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        shell=False,
    )
    if l_cp.returncode != 0:
        lint_errors.append((l_cp.stdout or l_cp.stderr or "").strip() or "buf lint failed")

    base_check = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", eff_base],
        cwd=root,
        capture_output=True,
        text=True,
        shell=False,
    )
    if base_check.returncode == 0:
        b_cp = subprocess.run(
            [buf_bin, "breaking", "--against", f".git#branch={eff_base}"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            shell=False,
        )
        if b_cp.returncode != 0:
            breaking_changes.append((b_cp.stderr or b_cp.stdout or "").strip() or "buf breaking check failed")
    return lint_errors, breaking_changes


def validate_contract_diff(
    project_root: str | None = None,
    base_ref: str = "",
    config_root: str | None = None,
) -> dict[str, Any]:
    """Validate newly added/modified OpenAPI/Proto/GraphQL contract symbols, lint, and breaking changes."""
    root = os.path.abspath(project_root or get_project_root())
    if not os.path.exists(os.path.join(root, ".git")):
        return _skipped_diff_result()

    eff_base = base_ref
    if not eff_base:
        try:
            from ngpowers.core.config import resolve_repo_target_branch

            eff_base = resolve_repo_target_branch(root, config_root or root) or "main"
        except Exception:
            eff_base = "main"
    eff_base = _sanitize_git_ref(eff_base)

    changed_lines_by_file = _collect_changed_contract_lines(root, eff_base)
    if not changed_lines_by_file:
        return _skipped_diff_result()

    changed_contracts = sorted(changed_lines_by_file.keys())
    added_endpoints: list[dict[str, str]] = []
    seen_eps: set[str] = set()
    for rel, lines in sorted(changed_lines_by_file.items()):
        for sym in _extract_contract_symbols_from_lines(rel, lines):
            if sym not in seen_eps:
                seen_eps.add(sym)
                added_endpoints.append({"file": rel, "symbol": sym})

    corpus = _collect_test_corpus(root)
    untested_endpoints = [item for item in added_endpoints if item["symbol"] not in corpus]

    breaking_tool_status: dict[str, str] = {}
    breaking_changes: list[str] = []
    lint_errors: list[str] = []
    has_openapi = any(os.path.splitext(p)[1].lower() in (".yaml", ".yml", ".json") for p in changed_contracts)
    has_proto = any(p.lower().endswith(".proto") for p in changed_contracts)

    if has_openapi:
        oasdiff_bin = shutil.which("oasdiff")
        breaking_tool_status["oasdiff"] = "installed" if oasdiff_bin else "not_installed"
        if oasdiff_bin:
            breaking_changes.extend(_run_oasdiff_breaking(root, eff_base, changed_contracts, oasdiff_bin))

    if has_proto:
        buf_bin = shutil.which("buf")
        has_buf_cfg = any(
            "buf.yaml" in filenames or "buf.work.yaml" in filenames
            for _dp, dirnames, filenames in os.walk(root)
            if not (dirnames.__setitem__(slice(None), [d for d in dirnames if d not in _IGNORED_CONTRACT_DIRS]))
        )
        if buf_bin and has_buf_cfg:
            breaking_tool_status["buf"] = "installed"
            proto_lint, proto_breaking = _run_buf_checks(root, eff_base, changed_contracts, buf_bin)
            lint_errors.extend(proto_lint)
            breaking_changes.extend(proto_breaking)
        else:
            breaking_tool_status["buf"] = "installed_no_config" if buf_bin else "not_installed"

    passed = len(untested_endpoints) == 0 and len(breaking_changes) == 0 and len(lint_errors) == 0
    return {
        "status": "passed" if passed else "failed",
        "passed": passed,
        "changed_contracts": changed_contracts,
        "added_endpoints": added_endpoints,
        "untested_endpoints": untested_endpoints,
        "breaking_changes": breaking_changes,
        "lint_errors": lint_errors,
        "breaking_tool_status": breaking_tool_status,
    }


def validate_contract_diff_for_targets(
    project_root: str,
    targets: list[dict[str, Any]] | None = None,
    base_ref: str = "",
) -> dict[str, Any]:
    """Run contract diff validation across one or more worktrees/component repos."""
    return aggregate_contract_diff_targets(
        project_root,
        targets,
        validate_contract_diff,
        base_ref=base_ref,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenAPI & Protobuf Contract Validator & Mock Generator.")
    parser.add_argument("--mock", help="Generate mock response for route path")
    parser.add_argument("--method", default="GET", help="HTTP method for --mock lookup (default: GET)")
    parser.add_argument("--diff", action="store_true", help="Validate changed OpenAPI/Proto/GraphQL contracts against test coverage")
    parser.add_argument("--base", default="", help="Git base ref for contract diff mode")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if contract diff gate fails")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.mock:
        mock = generate_mock_response(
            args.mock,
            method=args.method,
            project_root=args.project_root or get_project_root(),
        )
        print(json.dumps(mock, indent=2))
        return

    if args.diff:
        res = validate_contract_diff(project_root=args.project_root, base_ref=args.base)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[NGPowers] Contract Diff Gate: {res['status'].upper()}")
            if res["changed_contracts"]:
                print(f"Changed contracts: {', '.join(res['changed_contracts'])}")
            if res["untested_endpoints"]:
                print("Untested added/modified contract symbols:")
                for item in res["untested_endpoints"]:
                    print(f"  - {item['file']}: {item['symbol']}")
            if res["breaking_changes"]:
                print("Breaking changes:")
                for bc in res["breaking_changes"]:
                    print(f"  - {bc}")
            if res["lint_errors"]:
                print("Lint errors:")
                for le in res["lint_errors"]:
                    print(f"  - {le}")
        if args.strict and not res.get("passed", True):
            sys.exit(1)
        return

    res = validate_api_contracts(project_root=args.project_root)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print("[NGPowers] OpenAPI & API Contract Validation")
        print("=" * 80)
        print(f"Scanned {res['spec_files_count']} OpenAPI/Proto spec file(s).")
        print(f"Declared Spec Routes: {res['declared_routes_count']} | Code Implemented Routes: {res['actual_code_routes_count']}\n")
        if not res["unmatched_routes"]:
            print("[OK] All declared API contracts match code routes.")
        else:
            print("[!] Declared API contracts missing in code implementation:")
            for ur in res["unmatched_routes"]:
                print(f"  * {ur['method']} {ur['path']} (Responses: {', '.join(ur['responses'])})")


if __name__ == "__main__":
    main()
