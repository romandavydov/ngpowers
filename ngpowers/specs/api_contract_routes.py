"""OpenAPI/Protobuf spec discovery, path normalization, and method-aware code route matching."""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

import yaml

from ngpowers.core.config import AGENT_ENV_DIRS, get_project_root

_IGNORED_CONTRACT_DIRS = {".git", "node_modules", "vendor", "__pycache__"} | set(AGENT_ENV_DIRS)
_HTTP_METHOD_PREFIX_RE = re.compile(r"^(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s+", re.IGNORECASE)
_NEXT_ROUTE_FILENAMES = frozenset({"route.ts", "route.tsx", "route.js", "route.jsx"})
_NEXT_HANDLER_PATTERNS = (
    re.compile(r"\bexport\s+(?:async\s+)?function\s+(GET|POST|PUT|DELETE|PATCH)\b"),
    re.compile(r"\bexport\s+const\s+(GET|POST|PUT|DELETE|PATCH)\s*="),
)
# Each entry is (compiled_regex, method_group_idx_or_None, path_group_idx).
_CODE_ROUTE_PATTERNS: tuple[tuple[re.Pattern[str], int | None, int], ...] = (
    (
        re.compile(
            r"""(?:app|router|r|e|mux|api|bp|v\d+)\.(get|post|put|delete|patch|GET|POST|PUT|DELETE|PATCH)\s*\(\s*['"]([^'"]+)['"]"""
        ),
        1,
        2,
    ),
    (
        re.compile(
            r"""(?:app|router|r|e|mux|api|bp|v\d+)\.(?:route|Handle|HandleFunc)\s*\(\s*['"]([^'"]+)['"]"""
        ),
        None,
        1,
    ),
    (re.compile(r"""http\.Handle(?:Func)?\s*\(\s*['"]([^'"]+)['"]"""), None, 1),
    (re.compile(r'\.route\(\s*"(/[^"]+)"'), None, 1),
    (re.compile(r'#\[\s*(get|post|put|delete|patch)\s*\(\s*"(/[^"]+)"'), 1, 2),
    (re.compile(r'\.Map(Get|Post|Put|Delete|Patch)\s*\(\s*"([^"]+)"'), 1, 2),
    (re.compile(r'\[Http(Get|Post|Put|Delete|Patch)\s*\(\s*"([^"]+)"'), 1, 2),
    (re.compile(r'\[Route\s*\(\s*"([^"]+)"'), None, 1),
    (re.compile(r"""\b(GET|POST|PUT|DELETE|PATCH)\s*\(\s*['"](/[^'"]+)['"]"""), 1, 2),
)


def _normalize_route_path(path: str) -> str:
    """Normalize HTTP route paths and parameter tokens for exact/mounted comparisons."""
    raw = str(path or "").strip()
    if not raw:
        return ""
    raw = raw.split("?", 1)[0].split("#", 1)[0].strip()
    raw = _HTTP_METHOD_PREFIX_RE.sub("", raw)
    if not raw:
        return ""
    if not raw.startswith("/"):
        raw = "/" + raw
    raw = re.sub(r"/{2,}", "/", raw)
    if len(raw) > 1 and raw.endswith("/"):
        raw = raw[:-1]
    raw = re.sub(r"\[\.\.\.[^\]]+\]", "{param}", raw)
    raw = re.sub(r"\[[^\]]+\]", "{param}", raw)
    raw = re.sub(r"<[^>]+>", "{param}", raw)
    raw = re.sub(r"\{[^}]+\}", "{param}", raw)
    raw = re.sub(r"(?<=/)[:][A-Za-z_][A-Za-z0-9_]*", "{param}", raw)
    return raw


def _routes_match(declared: str, actual: str) -> bool:
    """Match normalized route paths (exact match or mounted sub-router suffix, never raw substring)."""
    norm_d = _normalize_route_path(declared)
    norm_a = _normalize_route_path(actual)
    if not norm_d or not norm_a:
        return False
    if norm_d == norm_a:
        return True
    if norm_a != "/" and norm_d.endswith("/" + norm_a.lstrip("/")):
        return True
    return False


def _mock_route_matches(spec_path: str, req_path: str) -> bool:
    """Allow OpenAPI path parameters to match concrete segments during --mock lookup."""
    if _routes_match(spec_path, req_path):
        return True
    s_parts = _normalize_route_path(spec_path).split("/")
    r_parts = _normalize_route_path(req_path).split("/")
    if len(s_parts) != len(r_parts):
        return False
    return all(sp == rp or sp == "{param}" for sp, rp in zip(s_parts, r_parts))


def _method_matches(declared_method: str | None, actual_method: str | None) -> bool:
    """Return True when HTTP methods match or either side is untyped (None)."""
    if not declared_method or not actual_method:
        return True
    return declared_method.upper() == actual_method.upper()


def _nextjs_route_from_relpath(rel_posix: str) -> str | None:
    """Derive a Next.js App Router API path from app/api/.../route.{ts,tsx,js,jsx}."""
    parts = rel_posix.replace("\\", "/").split("/")
    if not parts or parts[-1].lower() not in _NEXT_ROUTE_FILENAMES:
        return None
    api_idx = -1
    for i in range(len(parts) - 2):
        if parts[i] == "app" and parts[i + 1] == "api":
            api_idx = i + 1
            break
    if api_idx < 0:
        return None
    route_parts = []
    for seg in parts[api_idx:-1]:
        if seg.startswith("(") and seg.endswith(")"):
            continue
        if seg.startswith("[...") and seg.endswith("]"):
            route_parts.append("{" + seg[4:-1] + "}")
        elif seg.startswith("[") and seg.endswith("]"):
            route_parts.append("{" + seg[1:-1] + "}")
        else:
            route_parts.append(seg)
    return "/" + "/".join(route_parts) if route_parts else "/api"


def find_api_specs(project_root: str) -> list[str]:
    """Discover OpenAPI/Swagger/contract YAML/JSON files and Protobuf definitions."""
    spec_files: list[str] = []
    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in _IGNORED_CONTRACT_DIRS]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext in (".json", ".yaml", ".yml") and any(
                kw in file.lower() for kw in ("openapi", "swagger", "api_spec", "contract")
            ):
                spec_files.append(os.path.join(root, file))
            elif ext == ".proto":
                spec_files.append(os.path.join(root, file))
    return spec_files


def parse_openapi_routes(spec_file: str) -> list[dict[str, Any]]:
    """Parse HTTP operations from a single OpenAPI YAML/JSON document."""
    routes: list[dict[str, Any]] = []
    ext = os.path.splitext(spec_file)[1].lower()
    try:
        with open(spec_file, "r", encoding="utf-8", errors="ignore") as f:
            data = yaml.safe_load(f) if ext in (".yaml", ".yml") else json.load(f)

        if isinstance(data, dict) and isinstance(data.get("paths"), dict):
            for path_str, methods in data["paths"].items():
                if not isinstance(methods, dict):
                    continue
                for method_str, details in methods.items():
                    if method_str.upper() in ("GET", "POST", "PUT", "DELETE", "PATCH"):
                        responses = details.get("responses", {}) if isinstance(details, dict) else {}
                        routes.append({
                            "path": path_str,
                            "method": method_str.upper(),
                            "responses": list(responses.keys()) if isinstance(responses, dict) else [],
                            "summary": details.get("summary", "") if isinstance(details, dict) else "",
                        })
    except Exception as e:
        print(f"Warning parsing OpenAPI spec {spec_file}: {e}", file=sys.stderr)
    return routes


def _extract_leading_method(raw_route: str) -> str | None:
    m = _HTTP_METHOD_PREFIX_RE.match(raw_route.strip())
    return m.group(1).upper() if m else None


def scan_actual_code_routes(project_root: str) -> list[dict[str, Any]]:
    """Scan Go, Python, JS/TS, Rust, and C# source files for HTTP route registrations."""
    code_routes: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None, str]] = set()
    scan_exts = (".go", ".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".cs")

    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in _IGNORED_CONTRACT_DIRS]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext not in scan_exts:
                continue

            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, project_root).replace("\\", "/")

            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except Exception:
                continue

            next_route = _nextjs_route_from_relpath(rel_path)
            if next_route:
                norm_next = _normalize_route_path(next_route)
                next_methods: list[str] = []
                for npat in _NEXT_HANDLER_PATTERNS:
                    for verb in npat.findall(content):
                        v_up = verb.upper()
                        if v_up not in next_methods:
                            next_methods.append(v_up)
                for verb_opt in (next_methods if next_methods else [None]):
                    key = (norm_next, verb_opt, rel_path)
                    if key not in seen:
                        seen.add(key)
                        code_routes.append({"path": next_route, "method": verb_opt, "file": rel_path})

            for pat, method_grp, path_grp in _CODE_ROUTE_PATTERNS:
                for m in pat.finditer(content):
                    route_val = m.group(path_grp).strip()
                    if not route_val:
                        continue
                    norm_val = _normalize_route_path(route_val)
                    if not norm_val:
                        continue
                    method_val = (
                        m.group(method_grp).upper()
                        if method_grp is not None
                        else _extract_leading_method(route_val)
                    )
                    key = (norm_val, method_val, rel_path)
                    if key not in seen:
                        seen.add(key)
                        code_routes.append({"path": route_val, "method": method_val, "file": rel_path})

    return code_routes


def validate_api_contracts(project_root: str | None = None) -> dict[str, Any]:
    """Compare declared OpenAPI routes against code handlers using normalized path and method matching."""
    if not project_root:
        project_root = get_project_root()

    spec_files = find_api_specs(project_root)
    openapi_files = [
        sf for sf in spec_files
        if os.path.splitext(sf)[1].lower() in (".json", ".yaml", ".yml")
    ]
    proto_files = [
        sf for sf in spec_files
        if os.path.splitext(sf)[1].lower() == ".proto"
    ]

    declared_routes: list[dict[str, Any]] = []
    for sf in openapi_files:
        declared_routes.extend(parse_openapi_routes(sf))

    actual_routes = scan_actual_code_routes(project_root)

    unmatched_specs = [
        dr for dr in declared_routes
        if not any(
            _routes_match(dr["path"], ar["path"]) and _method_matches(dr.get("method"), ar.get("method"))
            for ar in actual_routes
        )
    ]

    return {
        "status": "success" if not unmatched_specs else "warning",
        "spec_files_count": len(spec_files),
        "openapi_files_count": len(openapi_files),
        "proto_files_count": len(proto_files),
        "declared_routes_count": len(declared_routes),
        "actual_code_routes_count": len(actual_routes),
        "unmatched_routes": unmatched_specs,
    }
