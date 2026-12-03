#!/usr/bin/env python3
"""
semantic_context.py - Local Domain Ontology Validator & Unified ContextProvider (Layer 5-7).
Validates ONTOLOGY.yml and aggregates semantic entities/relations, living specs, Knowledge Mesh
nodes, and generic configured MCP context connector slots into structured agent context.
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional
import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import AGENT_ENV_DIRS, bootstrap_framework_paths, get_project_root, get_pslc_config
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()


def validate_ontology(ontology_path: str) -> Dict[str, Any]:
    if not os.path.isfile(ontology_path):
        return {"passed": False, "file": ontology_path, "errors": [f"Ontology file not found: {ontology_path}"]}

    with open(ontology_path, "r", encoding="utf-8") as f:
        try:
            data = yaml.safe_load(f)
        except yaml.YAMLError as exc:
            return {"passed": False, "file": ontology_path, "errors": [f"YAML parse error: {exc}"]}

    errors: List[str] = []
    if not isinstance(data, dict):
        return {"passed": False, "file": ontology_path, "errors": ["Ontology root must be a YAML mapping."]}

    entities = data.get("entities")
    if not isinstance(entities, dict) or not entities:
        errors.append("Ontology must define a non-empty 'entities' mapping.")
        entities = {}

    for ename, emeta in entities.items():
        if not isinstance(emeta, dict):
            errors.append(f"Entity '{ename}' must map to a dictionary of states/allowed_actions.")
            continue
        if not isinstance(emeta.get("states"), list) or not emeta["states"]:
            errors.append(f"Entity '{ename}' must declare non-empty 'states' list.")
        if not isinstance(emeta.get("allowed_actions"), list) or not emeta["allowed_actions"]:
            errors.append(f"Entity '{ename}' must declare non-empty 'allowed_actions' list.")

    for idx, rel in enumerate(data.get("relations", []) or []):
        if not isinstance(rel, dict):
            errors.append(f"Relation at index {idx} must be a mapping.")
            continue
        src, dst = rel.get("from"), rel.get("to")
        if src not in entities:
            errors.append(f"Relation #{idx} source '{src}' is not declared in entities.")
        if dst not in entities:
            errors.append(f"Relation #{idx} target '{dst}' is not declared in entities.")

    return {
        "passed": len(errors) == 0,
        "file": ontology_path,
        "entity_count": len(entities),
        "relation_count": len(data.get("relations") or []),
        "errors": errors,
    }


class ContextProvider:
    """Aggregates semantic ontology, living specs, Knowledge Mesh nodes, and generic MCP connectors."""

    def __init__(self, project_root: Optional[str] = None, db_path: Optional[str] = None):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.db_path = resolve_db_path(db_path, project_root=self.project_root)

    def find_ontology_path(self) -> Optional[str]:
        for cand in (
            os.path.join(self.project_root, "ONTOLOGY.yml"),
            os.path.join(self.project_root, ".ngpowers", "ONTOLOGY.yml"),
        ):
            if os.path.isfile(cand):
                return cand
        return None

    def query(self, entity: Optional[str] = None, ontology_file: Optional[str] = None) -> Dict[str, Any]:
        ont_path = os.path.abspath(ontology_file) if ontology_file else self.find_ontology_path()
        ontology_data: Dict[str, Any] = {}
        if ont_path and os.path.isfile(ont_path):
            with open(ont_path, "r", encoding="utf-8") as f:
                try:
                    ontology_data = yaml.safe_load(f) or {}
                except yaml.YAMLError as exc:
                    return {
                        "status": "error",
                        "project_root": self.project_root,
                        "ontology_path": ont_path,
                        "errors": [f"YAML parse error: {exc}"],
                        "entities": {},
                        "relations": [],
                    }
        elif ontology_file:
            return {
                "status": "error",
                "project_root": self.project_root,
                "ontology_path": ont_path,
                "errors": [f"Ontology file not found: {ont_path}"],
                "entities": {},
                "relations": [],
            }

        raw_entities = ontology_data.get("entities", {}) if isinstance(ontology_data, dict) else {}
        if raw_entities and not isinstance(raw_entities, dict):
            return {
                "status": "error",
                "project_root": self.project_root,
                "ontology_path": ont_path,
                "errors": [f"Ontology 'entities' must be a YAML mapping, got {type(raw_entities).__name__}."],
                "entities": {},
                "relations": [],
            }

        entities = raw_entities or {}
        relations = ontology_data.get("relations", []) if isinstance(ontology_data, dict) else []
        if not isinstance(relations, list):
            relations = []
        if entity:
            entities = {k: v for k, v in entities.items() if k.lower() == entity.lower()}
            relations = [
                r for r in relations
                if isinstance(r, dict) and (
                    str(r.get("from", "")).lower() == entity.lower()
                    or str(r.get("to", "")).lower() == entity.lower()
                )
            ]

        living_specs: List[str] = []
        ignored_ctx_dirs = {".git", "node_modules", "templates"} | set(AGENT_ENV_DIRS)
        for dp, dns, fns in os.walk(self.project_root):
            dns[:] = [d for d in dns if d not in ignored_ctx_dirs]
            for fn in sorted(fns):
                if fn == "service_spec.md" or fn.endswith(".spec.md"):
                    living_specs.append(os.path.relpath(os.path.join(dp, fn), self.project_root).replace("\\", "/"))

        mesh_nodes: List[Dict[str, Any]] = []
        if os.path.isfile(self.db_path):
            db = StateDB(self.db_path)
            rows = db.run_query(
                "SELECT node_id, node_type, service_id, title, status FROM knowledge_mesh_nodes ORDER BY last_reviewed_at DESC LIMIT 25;",
                fetch_all=True,
            ) or []
            mesh_nodes = [
                {"node_id": r[0], "node_type": r[1], "service_id": r[2], "title": r[3], "status": r[4]}
                for r in rows
            ]

        connectors = get_pslc_config(self.project_root).get("context_connectors", {})
        return {
            "project_root": self.project_root,
            "ontology_path": ont_path,
            "entities": entities,
            "relations": relations,
            "living_specs": living_specs,
            "knowledge_mesh_nodes": mesh_nodes,
            "configured_connectors": {k: v for k, v in connectors.items() if v},
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Semantic Context & Ontology CLI")
    parser.add_argument("action", choices=["validate", "query"], default="query", nargs="?")
    parser.add_argument("--file", default="", help="Path to ONTOLOGY.yml")
    parser.add_argument("--entity", default="", help="Optional entity name filter for query")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    provider = ContextProvider()
    if args.action == "validate":
        target = args.file or provider.find_ontology_path() or os.path.join(provider.project_root, "ONTOLOGY.yml")
        res = validate_ontology(target)
    else:
        res = provider.query(entity=args.entity or None, ontology_file=args.file or None)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if (args.action == "validate" and not res.get("passed")) or res.get("status") == "error":
        sys.exit(1)


if __name__ == "__main__":
    main()
