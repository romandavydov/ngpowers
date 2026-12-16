#!/usr/bin/env python3
"""
validate_api_contract.py - OpenAPI & Protobuf Contract Validator & Mock Generator (Add REST API Endpoint 5⭐ Standard).
Validates Swagger/OpenAPI schemas against actual code routes (Go, TS, Python) and generates mock endpoint responses.
"""

import os
import sys
import re
import json
import shutil
import subprocess
import tempfile
import argparse
import yaml

def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
from load_config import AGENT_ENV_DIRS, get_project_root

_IGNORED_CONTRACT_DIRS = {".git", "node_modules", "vendor", "__pycache__"} | set(AGENT_ENV_DIRS)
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

def find_api_specs(project_root):
    spec_files = []
    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in _IGNORED_CONTRACT_DIRS]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext in (".json", ".yaml", ".yml") and any(kw in file.lower() for kw in ("openapi", "swagger", "api_spec", "contract")):
                spec_files.append(os.path.join(root, file))
            elif ext == ".proto":
                spec_files.append(os.path.join(root, file))
    return spec_files

def parse_openapi_routes(spec_file):
    routes = []
    ext = os.path.splitext(spec_file)[1].lower()

    try:
        with open(spec_file, "r", encoding="utf-8", errors="ignore") as f:
            if ext in (".yaml", ".yml"):
                data = yaml.safe_load(f)
            else:
                data = json.load(f)

        if isinstance(data, dict) and "paths" in data:
            paths = data["paths"]
            for path_str, methods in paths.items():
                if isinstance(methods, dict):
                    for method_str, details in methods.items():
                        if method_str.upper() in ("GET", "POST", "PUT", "DELETE", "PATCH"):
                            responses = details.get("responses", {}) if isinstance(details, dict) else {}
                            routes.append({
                                "path": path_str,
                                "method": method_str.upper(),
                                "responses": list(responses.keys()),
                                "summary": details.get("summary", "") if isinstance(details, dict) else ""
                            })
    except Exception as e:
        print(f"Warning parsing OpenAPI spec {spec_file}: {e}", file=sys.stderr)

    return routes

def scan_actual_code_routes(project_root):
    code_routes = []
    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in _IGNORED_CONTRACT_DIRS]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext not in (".go", ".py", ".ts", ".js"):
                continue

            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, project_root).replace("\\", "/")

            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()

                matches = re.findall(r'(?:GET|POST|PUT|DELETE|PATCH|app\.(?:get|post|put|delete)|router\.(?:GET|POST|PUT|DELETE))\s*\(?\s*[\'"]([^\'"]+)[\'"]', content, re.IGNORECASE)
                for m in matches:
                    code_routes.append({"path": m, "file": rel_path})
            except Exception:
                pass

    return code_routes

def validate_api_contracts(project_root=None):
    if not project_root:
        project_root = get_project_root()

    spec_files = find_api_specs(project_root)
    declared_routes = []
    for sf in spec_files:
        declared_routes.extend(parse_openapi_routes(sf))

    actual_routes = scan_actual_code_routes(project_root)

    unmatched_specs = []
    for dr in declared_routes:
        matched = False
        for ar in actual_routes:
            if dr["path"] in ar["path"] or ar["path"] in dr["path"]:
                matched = True
                break
        if not matched:
            unmatched_specs.append(dr)

    return {
        "status": "success" if not unmatched_specs else "warning",
        "spec_files_count": len(spec_files),
        "declared_routes_count": len(declared_routes),
        "actual_code_routes_count": len(actual_routes),
        "unmatched_routes": unmatched_specs
    }

def generate_mock_response(route_path, method="GET"):
    mock_data = {
        "status": 200,
        "message": f"Mock response for {method} {route_path}",
        "data": {
            "id": "MOCK-12345",
            "timestamp": "2026-07-30T16:16:00Z",
            "active": True
        }
    }
    return mock_data


def _is_contract_file_path(rel_posix):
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


def _extract_contract_symbols_from_lines(rel_posix, lines):
    ext = os.path.splitext(rel_posix)[1].lower()
    symbols = []
    seen = set()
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


def _collect_test_corpus(project_root):
    roots = []
    for sub in ("tests", "services", "apps", "web"):
        cand = os.path.join(project_root, sub)
        if os.path.isdir(cand):
            roots.append(cand)
    try:
        from load_config import get_external_test_roots
        for ext_entry in get_external_test_roots(project_root):
            p = ext_entry.get("abs_path")
            if p and os.path.exists(p):
                roots.append(p)
    except Exception:
        pass

    test_exts = (".py", ".go", ".ts", ".tsx", ".js", ".jsx", ".rs", ".cs")
    chunks = []
    seen = set()
    for r in roots:
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if d not in _IGNORED_CONTRACT_DIRS]
            for fn in filenames:
                low = fn.lower()
                if not low.endswith(test_exts):
                    continue
                if (
                    "test" in low
                    or "spec" in low
                    or "/tests/" in dirpath.replace("\\", "/").lower()
                ):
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


def validate_contract_diff(project_root=None, base_ref=""):
    """Validate newly added/modified OpenAPI/Proto/GraphQL contract symbols have test coverage."""
    root = os.path.abspath(project_root or get_project_root())
    if not os.path.exists(os.path.join(root, ".git")):
        return {
            "status": "skipped",
            "passed": True,
            "changed_contracts": [],
            "added_endpoints": [],
            "untested_endpoints": [],
            "breaking_changes": [],
            "breaking_tool_status": {},
        }

    eff_base = base_ref
    if not eff_base:
        try:
            from load_config import resolve_repo_target_branch
            eff_base = resolve_repo_target_branch(root, root) or "main"
        except Exception:
            eff_base = "main"

    eff_base = _sanitize_git_ref(eff_base)

    changed_lines_by_file = {}
    diff_three_dot = f"{eff_base}...HEAD"
    diff_cmds = [
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", diff_three_dot],
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "--cached"],
    ]
    for cmd in diff_cmds:
        try:
            cp = subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, shell=False)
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

    if not changed_lines_by_file:
        return {
            "status": "skipped",
            "passed": True,
            "changed_contracts": [],
            "added_endpoints": [],
            "untested_endpoints": [],
            "breaking_changes": [],
            "breaking_tool_status": {},
        }

    changed_contracts = sorted(changed_lines_by_file.keys())
    added_endpoints = []
    seen_eps = set()
    for rel, lines in sorted(changed_lines_by_file.items()):
        for sym in _extract_contract_symbols_from_lines(rel, lines):
            if sym not in seen_eps:
                seen_eps.add(sym)
                added_endpoints.append({"file": rel, "symbol": sym})

    corpus = _collect_test_corpus(root)
    untested_endpoints = [
        item for item in added_endpoints
        if item["symbol"] not in corpus
    ]

    breaking_tool_status = {}
    breaking_changes = []
    has_openapi = any(os.path.splitext(p)[1].lower() in (".yaml", ".yml", ".json") for p in changed_contracts)
    has_proto = any(p.lower().endswith(".proto") for p in changed_contracts)

    if has_openapi:
        oasdiff_bin = shutil.which("oasdiff")
        breaking_tool_status["oasdiff"] = "installed" if oasdiff_bin else "not_installed"
        if oasdiff_bin:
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
                diff_two_dot = f"{eff_base}..HEAD"
                diff_branch = subprocess.run(
                    ["git", "diff", "--quiet", diff_two_dot],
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
                    git_show_spec = f"{use_base_ref}:{rel}"
                    show_cp = subprocess.run(
                        ["git", "show", git_show_spec],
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
    if has_proto:
        buf_bin = shutil.which("buf")
        has_buf_cfg = False
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _IGNORED_CONTRACT_DIRS]
            if "buf.yaml" in filenames or "buf.work.yaml" in filenames:
                has_buf_cfg = True
                break
        if buf_bin and has_buf_cfg:
            breaking_tool_status["buf"] = "installed"
            base_check = subprocess.run(
                ["git", "rev-parse", "--verify", "--quiet", eff_base],
                cwd=root,
                capture_output=True,
                text=True,
                shell=False,
            )
            if base_check.returncode == 0:
                buf_against = f".git#branch={eff_base}"
                b_cp = subprocess.run(
                    [buf_bin, "breaking", "--against", buf_against],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                    shell=False,
                )
                if b_cp.returncode != 0:
                    msg = (b_cp.stderr or b_cp.stdout or "").strip() or "buf breaking check failed"
                    breaking_changes.append(msg)
        else:
            breaking_tool_status["buf"] = "installed_no_config" if buf_bin else "not_installed"

    passed = len(untested_endpoints) == 0 and len(breaking_changes) == 0
    return {
        "status": "passed" if passed else "failed",
        "passed": passed,
        "changed_contracts": changed_contracts,
        "added_endpoints": added_endpoints,
        "untested_endpoints": untested_endpoints,
        "breaking_changes": breaking_changes,
        "breaking_tool_status": breaking_tool_status,
    }


def main():
    parser = argparse.ArgumentParser(description="OpenAPI & Protobuf Contract Validator & Mock Generator.")
    parser.add_argument("--mock", help="Generate mock response for route path")
    parser.add_argument("--diff", action="store_true", help="Validate changed OpenAPI/Proto/GraphQL contracts against test coverage")
    parser.add_argument("--base", default="", help="Git base ref for contract diff mode")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if contract diff gate fails")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.mock:
        mock = generate_mock_response(args.mock)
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
        if args.strict and not res.get("passed", True):
            sys.exit(1)
        return

    res = validate_api_contracts(project_root=args.project_root)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"[NGPowers] OpenAPI & API Contract Validation")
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
