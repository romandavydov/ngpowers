"""OpenAPI-backed mock payload extraction with explicit static fallback stub."""

from __future__ import annotations

import json
import os
from typing import Any

import yaml

from ngpowers.specs.api_contract_routes import _mock_route_matches, find_api_specs


def _resolve_openapi_ref(doc: dict[str, Any], ref: str) -> dict[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    node: Any = doc
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, dict) else None


def _synthesize_schema_sample(doc: dict[str, Any], schema: Any, depth: int = 0) -> Any:
    if depth > 3 or not isinstance(schema, dict):
        return None
    ref = schema.get("$ref")
    if isinstance(ref, str):
        resolved = _resolve_openapi_ref(doc, ref)
        if resolved is not None:
            return _synthesize_schema_sample(doc, resolved, depth + 1)
    if "example" in schema:
        return schema["example"]
    if "default" in schema:
        return schema["default"]
    enum_vals = schema.get("enum")
    if isinstance(enum_vals, list) and enum_vals:
        return enum_vals[0]

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        schema_type = next((t for t in schema_type if t != "null"), "string")

    if schema_type == "object" or (not schema_type and isinstance(schema.get("properties"), dict)):
        props = schema.get("properties")
        if not isinstance(props, dict):
            return {}
        return {k: _synthesize_schema_sample(doc, v, depth + 1) for k, v in props.items()}
    if schema_type == "array":
        item_sample = _synthesize_schema_sample(doc, schema.get("items"), depth + 1)
        return [item_sample] if item_sample is not None else []
    if schema_type == "integer":
        return 0
    if schema_type == "number":
        return 0.0
    if schema_type == "boolean":
        return True
    if schema_type == "string":
        fmt = str(schema.get("format") or "").lower()
        if fmt == "uuid":
            return "00000000-0000-4000-8000-000000000000"
        if fmt == "date-time":
            return "2026-01-01T00:00:00Z"
        if fmt == "date":
            return "2026-01-01"
        if fmt == "email":
            return "user@example.com"
        return "string"
    return None


def _extract_openapi_mock(route_path: str, method: str, project_root: str) -> dict[str, Any] | None:
    target_method = method.lower()
    for sf in find_api_specs(project_root):
        ext = os.path.splitext(sf)[1].lower()
        if ext not in (".json", ".yaml", ".yml"):
            continue
        try:
            with open(sf, "r", encoding="utf-8", errors="ignore") as f:
                data = yaml.safe_load(f) if ext in (".yaml", ".yml") else json.load(f)
        except Exception:
            continue
        if not isinstance(data, dict) or not isinstance(data.get("paths"), dict):
            continue
        for spec_path, methods in data["paths"].items():
            if not isinstance(methods, dict) or not _mock_route_matches(spec_path, route_path):
                continue
            op = methods.get(target_method)
            if not isinstance(op, dict):
                continue
            responses = op.get("responses")
            if not isinstance(responses, dict):
                continue
            status_key = None
            for cand in ("200", "201"):
                if cand in responses:
                    status_key = cand
                    break
            if status_key is None:
                for k in sorted(responses.keys(), key=lambda x: str(x)):
                    if str(k).startswith("2"):
                        status_key = k
                        break
            if status_key is None:
                continue
            resp_obj = responses.get(status_key)
            if isinstance(resp_obj, dict) and isinstance(resp_obj.get("$ref"), str):
                resp_obj = _resolve_openapi_ref(data, resp_obj["$ref"])
            if not isinstance(resp_obj, dict):
                continue
            media = (
                ((resp_obj.get("content") or {}).get("application/json"))
                if isinstance(resp_obj.get("content"), dict)
                else None
            )
            if not isinstance(media, dict):
                continue
            payload = None
            if "example" in media:
                payload = media["example"]
            elif isinstance(media.get("examples"), dict) and media["examples"]:
                first_ex = next(iter(media["examples"].values()))
                if isinstance(first_ex, dict) and "value" in first_ex:
                    payload = first_ex["value"]
            elif isinstance(media.get("schema"), dict):
                payload = _synthesize_schema_sample(data, media["schema"])
            if payload is None:
                continue
            status_int = int(status_key) if str(status_key).isdigit() else 200
            return {
                "status": status_int,
                "method": method.upper(),
                "route": route_path,
                "source": "openapi_schema",
                "stub": False,
                "data": payload,
            }
    return None


def generate_mock_response(
    route_path: str,
    method: str = "GET",
    project_root: str | None = None,
) -> dict[str, Any]:
    """Return an OpenAPI-derived mock response when matched, or an explicit static fallback stub."""
    method_up = method.upper()
    if project_root:
        from_spec = _extract_openapi_mock(route_path, method_up, project_root)
        if from_spec is not None:
            return from_spec
    return {
        "status": 200,
        "method": method_up,
        "route": route_path,
        "source": "static_fallback",
        "stub": True,
        "message": f"Static placeholder mock for {method_up} {route_path} (no matching OpenAPI schema found)",
        "data": {
            "id": "MOCK-12345",
            "timestamp": "2026-01-01T00:00:00Z",
            "active": True,
        },
    }
