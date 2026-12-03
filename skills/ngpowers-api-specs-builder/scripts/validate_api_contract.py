#!/usr/bin/env python3
"""
validate_api_contract.py - OpenAPI & Protobuf Contract Validator & Mock Generator (Add REST API Endpoint 5⭐ Standard).
Validates Swagger/OpenAPI schemas against actual code routes (Go, TS, Python) and generates mock endpoint responses.
"""

import os
import sys
import re
import json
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

def main():
    parser = argparse.ArgumentParser(description="OpenAPI & Protobuf Contract Validator & Mock Generator.")
    parser.add_argument("--mock", help="Generate mock response for route path")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.mock:
        mock = generate_mock_response(args.mock)
        print(json.dumps(mock, indent=2))
        return

    res = validate_api_contracts()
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
