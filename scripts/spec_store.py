#!/usr/bin/env python3
"""
spec_store.py - Native NGPowers Spec Store Registry & Capability Conflict Locks (SDD 2.0).
Enables `separate_repo` specs, cross-repo `references:` resolution, and multi-task
`change_capability_locks` without fragile Git submodules.
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, get_project_root, get_specs_config
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()


def get_ngpowers_home() -> str:
    env_home = os.environ.get("NGPOWERS_HOME")
    if env_home:
        return os.path.abspath(env_home)
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".ngpowers"))


def get_registry_path() -> str:
    return os.path.join(get_ngpowers_home(), "stores", "registry.json")


def _load_registry() -> Dict[str, Any]:
    reg_path = get_registry_path()
    if os.path.isfile(reg_path):
        try:
            with open(reg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"stores": {}}


def _save_registry(data: Dict[str, Any]) -> None:
    reg_path = get_registry_path()
    os.makedirs(os.path.dirname(reg_path), exist_ok=True)
    with open(reg_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def register_store(name: str, store_path: str, description: str = "") -> Dict[str, Any]:
    abs_store = os.path.abspath(store_path)
    reg = _load_registry()
    reg.setdefault("stores", {})[name] = {
        "name": name,
        "path": abs_store.replace("\\", "/"),
        "description": description,
        "exists": os.path.isdir(abs_store),
    }
    _save_registry(reg)
    return reg["stores"][name]


def list_stores() -> Dict[str, Dict[str, Any]]:
    return _load_registry().get("stores", {})


def resolve_store_path(name: str = "", project_root: Optional[str] = None) -> Optional[str]:
    if not name and project_root:
        name = get_specs_config(project_root).get("store", {}).get("name", "")
    if not name:
        return None
    entry = list_stores().get(name)
    if entry:
        p = entry.get("path")
        if p and os.path.isdir(p):
            return os.path.abspath(p)
    return None


def resolve_reference_specs(project_root: Optional[str] = None) -> List[Dict[str, str]]:
    """Resolves read-only cross-repo specs declared in `specs.store.references`."""
    root = os.path.abspath(project_root or get_project_root())
    refs = get_specs_config(root).get("store", {}).get("references", []) or []
    found: List[Dict[str, str]] = []
    for ref_name in refs:
        store_dir = resolve_store_path(str(ref_name))
        if not store_dir:
            continue
        for dp, dns, fns in os.walk(store_dir):
            dns[:] = [d for d in dns if d not in (".git", "node_modules")]
            for fn in sorted(fns):
                if fn == "service_spec.md" or fn.endswith(".spec.md"):
                    found.append({
                        "store": str(ref_name),
                        "path": os.path.join(dp, fn).replace("\\", "/"),
                    })
    return found


def doctor_stores(project_root: Optional[str] = None) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    cfg = get_specs_config(root).get("store", {})
    stores = list_stores()
    issues = []

    mode = cfg.get("mode", "local")
    primary = cfg.get("name", "")
    if mode == "separate_repo":
        if not primary:
            issues.append("specs.store.mode is 'separate_repo' but specs.store.name is empty.")
        elif primary not in stores or not os.path.isdir(stores[primary]["path"]):
            issues.append(f"Primary spec store '{primary}' is not registered or path does not exist.")

    for ref in cfg.get("references", []) or []:
        if ref not in stores or not os.path.isdir(stores[ref]["path"]):
            issues.append(f"Referenced store '{ref}' is missing on disk.")

    return {
        "healthy": len(issues) == 0,
        "mode": mode,
        "primary_store": primary,
        "registered_stores": stores,
        "issues": issues,
    }


def _resolve_lock_db_path(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    store_name: str = "",
) -> str:
    if db_path:
        return db_path
    root = os.path.abspath(project_root or get_project_root())
    store_dir = resolve_store_path(name=store_name, project_root=root)
    if not store_dir:
        stores = list_stores()
        if len(stores) == 1:
            sole_entry = next(iter(stores.values()))
            cand = sole_entry.get("path", "")
            if cand and os.path.isdir(cand):
                store_dir = os.path.abspath(cand)
    if store_dir:
        store_ng = os.path.join(store_dir, ".ngpowers")
        os.makedirs(store_ng, exist_ok=True)
        return os.path.join(store_ng, "locks.db")
    return resolve_db_path(None, project_root=root)


def acquire_lock(
    task_id: str,
    capability: str,
    service: str = "",
    owner: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    store_name: str = "",
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(_resolve_lock_db_path(root, db_path=db_path, store_name=store_name))
    conflicts = db.run_query(
        "SELECT task_id, owner FROM change_capability_locks WHERE capability = ? AND service = ? AND status = 'active' AND task_id != ?;",
        (capability, service, task_id),
        fetch_all=True,
    ) or []
    if conflicts:
        return {
            "status": "conflict",
            "capability": capability,
            "service": service,
            "held_by": [{"task_id": r[0], "owner": r[1]} for r in conflicts],
        }

    db.run_query(
        """
        INSERT INTO change_capability_locks (task_id, service, capability, status, owner, locked_at)
        VALUES (?, ?, ?, 'active', ?, CURRENT_TIMESTAMP)
        ON CONFLICT(service, capability, task_id) DO UPDATE SET status='active', owner=excluded.owner, locked_at=CURRENT_TIMESTAMP;
        """,
        (task_id, service, capability, owner),
        commit=True,
    )
    return {"status": "acquired", "task_id": task_id, "service": service, "capability": capability}


def release_lock(
    task_id: str,
    capability: Optional[str] = None,
    service: Optional[str] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    store_name: str = "",
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(_resolve_lock_db_path(root, db_path=db_path, store_name=store_name))
    if capability is not None:
        db.run_query(
            "UPDATE change_capability_locks SET status = 'released' WHERE task_id = ? AND capability = ?;",
            (task_id, capability),
            commit=True,
        )
    else:
        db.run_query(
            "UPDATE change_capability_locks SET status = 'released' WHERE task_id = ?;",
            (task_id,),
            commit=True,
        )
    return {"status": "released", "task_id": task_id, "capability": capability or "*"}


def list_locks(project_root: Optional[str] = None, db_path: Optional[str] = None, store_name: str = "") -> List[Dict[str, Any]]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(_resolve_lock_db_path(root, db_path=db_path, store_name=store_name))
    rows = db.run_query(
        "SELECT task_id, service, capability, status, owner, locked_at FROM change_capability_locks WHERE status = 'active' ORDER BY locked_at DESC;",
        fetch_all=True,
    ) or []
    return [
        {"task_id": r[0], "service": r[1], "capability": r[2], "status": r[3], "owner": r[4], "locked_at": r[5]}
        for r in rows
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Spec Store & Capability Lock Manager")
    parser.add_argument(
        "action",
        choices=["register", "list", "doctor", "resolve", "references", "acquire-lock", "release-lock", "list-locks"],
    )
    parser.add_argument("--name", default="", help="Spec store ID")
    parser.add_argument("--path", default="", help="Local directory path to spec store repo")
    parser.add_argument("--desc", default="", help="Store description")
    parser.add_argument("--task", default="", help="Task ID for capability lock")
    parser.add_argument("--service", default="", help="Service ID for capability lock")
    parser.add_argument("--capability", default="", help="Capability slug")
    parser.add_argument("--owner", default="", help="Owner identifier")
    parser.add_argument("--store", default="", help="Optional Spec Store name for shared capability locks")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "register":
        if not args.name or not args.path:
            parser.error("register requires --name and --path")
        res = register_store(args.name, args.path, args.desc)
    elif args.action == "list":
        res = list_stores()
    elif args.action == "doctor":
        res = doctor_stores()
    elif args.action == "resolve":
        res = {"name": args.name, "path": resolve_store_path(args.name, get_project_root())}
    elif args.action == "references":
        res = resolve_reference_specs()
    elif args.action == "acquire-lock":
        if not args.task or not args.capability:
            parser.error("acquire-lock requires --task and --capability")
        res = acquire_lock(args.task, args.capability, args.service, args.owner, store_name=args.store)
    elif args.action == "release-lock":
        if not args.task:
            parser.error("release-lock requires --task")
        res = release_lock(args.task, args.capability or None, args.service or None, store_name=args.store)
    else:
        res = list_locks(store_name=args.store)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and (res.get("healthy") is False or res.get("status") == "conflict"):
        sys.exit(1)


if __name__ == "__main__":
    main()
