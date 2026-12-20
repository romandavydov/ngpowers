"""Template pack discovery, resolution, inheritance, forking, and managed syncing."""

import json
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple
import yaml

from ngpowers.core.config import (
    get_framework_root,
    get_project_root,
    is_junction_or_symlink,
    resolve_template_pack_name,
)

DOCUMENT_TEMPLATE_FILES: Tuple[str, ...] = (
    "backlog_item.md",
    "capability_spec.md",
    "delta_spec.md",
    "epic_decomposition.md",
    "frontend_spec.md",
    "intent_lite.md",
    "micro_adr.md",
    "opportunity_tree.md",
    "outcome_review.md",
    "postmortem.md",
    "prd.md",
    "product_context.md",
    "purpose.md",
    "service_spec.md",
    "specs_topology.md",
    "subtask_spec.md",
    "SYSTEM_MAP.md",
    "task.md",
    "walkthrough.md",
    "workspace_master_spec.md",
)

SHARED_ENGINE_SUBDIRS: Tuple[str, ...] = (
    "ci",
    "flows",
    "handoffs",
    "policies",
    "runbooks",
    "security",
)

SHARED_ENGINE_FILES: Tuple[str, ...] = (
    "config.yml",
    "events_config.yml",
    "ONTOLOGY.yml",
    "service_passport.yml",
    "service_passport_release_artifact.yml",
)

TEMPLATE_PACKS_DIRNAME = "template-packs"
BUILTIN_PACKS_SUBDIR = "packs"
PACK_MANIFEST_FILE = "pack.yml"
MANAGED_MARKER_FILE = ".ngpowers_managed"
MANAGED_KIND_PACK = "templates_pack"
DEFAULT_PACK_NAME = "en"
PACK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _get_ngpowers_home() -> str:
    env_home = os.environ.get("NGPOWERS_HOME")
    if env_home:
        return os.path.abspath(env_home)
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".ngpowers"))


def get_project_packs_dir(project_root: Optional[str] = None) -> str:
    root = os.path.abspath(project_root or get_project_root())
    return os.path.join(root, ".ngpowers", TEMPLATE_PACKS_DIRNAME)


def get_global_packs_dir() -> str:
    return os.path.join(_get_ngpowers_home(), TEMPLATE_PACKS_DIRNAME)


def get_builtin_packs_dir(framework_root: Optional[str] = None) -> str:
    fw_root = os.path.abspath(framework_root or get_framework_root())
    return os.path.join(fw_root, "templates", BUILTIN_PACKS_SUBDIR)


def validate_pack_name(name: str) -> str:
    """Validate a template pack identifier derived from a directory basename."""
    clean = str(name or "").strip()
    if not clean or ".." in clean or "/" in clean or "\\" in clean or not PACK_NAME_RE.match(clean):
        raise ValueError(
            f"Invalid template pack name '{name}'. Use 1-64 characters: letters, digits, '.', '_', '-'."
        )
    return clean


def _read_yaml_dict(path: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def _list_pack_markdown_files(pack_dir: str) -> List[str]:
    if not os.path.isdir(pack_dir):
        return []
    return sorted(
        fn
        for fn in os.listdir(pack_dir)
        if fn.lower().endswith(".md") and os.path.isfile(os.path.join(pack_dir, fn))
    )


def load_pack_manifest(pack_dir: str, pack_id: str) -> Dict[str, Any]:
    """
    Load optional `pack.yml` metadata for a pack directory.
    Directory basename always defines `id` so copying and renaming a folder works without edits.
    """
    raw = _read_yaml_dict(os.path.join(pack_dir, PACK_MANIFEST_FILE))
    language = str(raw.get("language") or "").strip().lower()
    if not language:
        language = "ru" if pack_id.lower() == "ru" else DEFAULT_PACK_NAME
    extends_raw = raw.get("extends")
    if pack_id == DEFAULT_PACK_NAME and not extends_raw:
        extends = None
    elif extends_raw is None:
        extends = DEFAULT_PACK_NAME if pack_id != DEFAULT_PACK_NAME else None
    else:
        extends = str(extends_raw).strip() or None
        if extends == pack_id:
            extends = None
    description = str(raw.get("description") or "").strip()
    validation_raw = raw.get("validation") if "validation" in raw else None
    validation = validation_raw if isinstance(validation_raw, dict) else {}
    return {
        "id": pack_id,
        "language": language,
        "extends": extends,
        "description": description,
        "validation": validation,
        "validation_raw": validation_raw,
        "has_manifest": os.path.isfile(os.path.join(pack_dir, PACK_MANIFEST_FILE)),
    }


def _scan_packs_root(
    root_dir: str,
    scope: str,
    registry: Dict[str, Dict[str, Any]],
) -> None:
    if not os.path.isdir(root_dir):
        return
    for entry in sorted(os.listdir(root_dir)):
        if entry.startswith(".") or not PACK_NAME_RE.match(entry):
            continue
        pack_dir = os.path.join(root_dir, entry)
        if not os.path.isdir(pack_dir):
            continue
        md_files = _list_pack_markdown_files(pack_dir)
        manifest_path = os.path.join(pack_dir, PACK_MANIFEST_FILE)
        if not md_files and not os.path.isfile(manifest_path):
            continue
        manifest = load_pack_manifest(pack_dir, entry)
        prev = registry.get(entry)
        shadowed = list(prev.get("shadowed_scopes") or []) if prev else []
        if prev:
            shadowed.append(prev["scope"])
        registry[entry] = {
            "name": entry,
            "scope": scope,
            "path": os.path.abspath(pack_dir),
            "language": manifest["language"],
            "extends": manifest["extends"],
            "description": manifest["description"],
            "has_manifest": manifest["has_manifest"],
            "validation": manifest["validation"],
            "validation_raw": manifest["validation_raw"],
            "overrides": md_files,
            "shadowed_scopes": shadowed,
        }


def discover_template_packs(
    project_root: Optional[str] = None,
    framework_root: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Discover template packs across scopes (precedence: project > global > builtin).
    Built-in `en` lives at `<framework>/templates/`; additional built-ins live under `templates/packs/`.
    """
    fw_root = os.path.abspath(framework_root or get_framework_root())
    en_root = os.path.join(fw_root, "templates")
    registry: Dict[str, Dict[str, Any]] = {}

    if os.path.isdir(en_root):
        manifest = load_pack_manifest(en_root, DEFAULT_PACK_NAME)
        en_md = [fn for fn in _list_pack_markdown_files(en_root) if fn in DOCUMENT_TEMPLATE_FILES]
        registry[DEFAULT_PACK_NAME] = {
            "name": DEFAULT_PACK_NAME,
            "scope": "builtin",
            "path": os.path.abspath(en_root),
            "language": manifest["language"],
            "extends": None,
            "description": manifest["description"] or "Built-in English artifact templates (default)",
            "has_manifest": manifest["has_manifest"],
            "validation": manifest["validation"],
            "validation_raw": manifest["validation_raw"],
            "overrides": en_md,
            "shadowed_scopes": [],
        }

    _scan_packs_root(get_builtin_packs_dir(fw_root), "builtin", registry)
    _scan_packs_root(get_global_packs_dir(), "global", registry)
    if project_root:
        _scan_packs_root(get_project_packs_dir(project_root), "project", registry)
    return registry


def _merge_validation_dicts(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = {k: dict(v) if isinstance(v, dict) else v for k, v in base.items()}
    for kind, spec in override.items():
        if not isinstance(spec, dict):
            merged[kind] = spec
            continue
        cur = dict(merged.get(kind)) if isinstance(merged.get(kind), dict) else {}
        if spec.get("replace_keywords"):
            cur["replace_keywords"] = True
            if isinstance(spec.get("required_keywords"), dict):
                cur["required_keywords"] = {
                    sk: list(pats)
                    for sk, pats in spec["required_keywords"].items()
                    if isinstance(pats, list)
                }
        elif isinstance(spec.get("required_keywords"), dict):
            kw_map = {
                sk: list(pats)
                for sk, pats in (cur.get("required_keywords") or {}).items()
                if isinstance(pats, list)
            }
            for sk, pats in spec["required_keywords"].items():
                if not isinstance(pats, list):
                    continue
                existing = kw_map.setdefault(sk, [])
                for pat in pats:
                    if pat not in existing:
                        existing.append(pat)
            cur["required_keywords"] = kw_map
        if isinstance(spec.get("forbidden_placeholders"), list):
            ph_list = list(cur.get("forbidden_placeholders") or [])
            for ph in spec["forbidden_placeholders"]:
                if ph not in ph_list:
                    ph_list.append(ph)
            cur["forbidden_placeholders"] = ph_list
        merged[kind] = cur
    return merged


def resolve_template_pack(
    pack_name: str,
    project_root: Optional[str] = None,
    framework_root: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Resolve a template pack and its `extends` inheritance chain (always falling back to built-in `en`).
    """
    clean_name = validate_pack_name(pack_name)
    fw_root = os.path.abspath(framework_root or get_framework_root())
    registry = discover_template_packs(project_root=project_root, framework_root=fw_root)
    if clean_name not in registry:
        available = ", ".join(sorted(registry.keys()))
        raise ValueError(f"Unknown template pack '{clean_name}'. Available packs: {available}")

    chain: List[str] = []
    seen = set()
    cursor: Optional[str] = clean_name
    while cursor and cursor not in seen:
        if cursor not in registry:
            break
        seen.add(cursor)
        chain.append(cursor)
        cursor = registry[cursor].get("extends")

    if DEFAULT_PACK_NAME in registry and DEFAULT_PACK_NAME not in seen:
        chain.append(DEFAULT_PACK_NAME)

    # Apply from base ancestor -> leaf pack so leaf overrides take priority
    resolved_files: Dict[str, str] = {}
    merged_validation: Dict[str, Any] = {}
    for step_name in reversed(chain):
        meta = registry[step_name]
        step_dir = meta["path"]
        for fn in meta["overrides"]:
            resolved_files[fn] = os.path.join(step_dir, fn)
        if meta.get("validation"):
            merged_validation = _merge_validation_dicts(merged_validation, meta["validation"])

    leaf = registry[clean_name]
    is_pure_builtin_en = (
        clean_name == DEFAULT_PACK_NAME
        and leaf["scope"] == "builtin"
        and len(chain) == 1
    )
    return {
        "name": clean_name,
        "scope": leaf["scope"],
        "path": leaf["path"],
        "language": leaf["language"],
        "description": leaf["description"],
        "chain": chain,
        "overrides": list(leaf["overrides"]),
        "files": resolved_files,
        "validation": merged_validation,
        "is_pure_builtin_en": is_pure_builtin_en,
    }


def fork_template_pack(
    source_pack: str,
    new_name: str,
    scope: str = "project",
    project_root: Optional[str] = None,
    framework_root: Optional[str] = None,
    language: Optional[str] = None,
    description: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Materialize a full editable copy of `source_pack` into project or global `template-packs/<new_name>/`.
    """
    target_name = validate_pack_name(new_name)
    norm_scope = str(scope or "project").strip().lower()
    if norm_scope not in ("project", "global"):
        raise ValueError(f"Invalid scope '{scope}'. Expected 'project' or 'global'.")

    resolved = resolve_template_pack(
        source_pack,
        project_root=project_root,
        framework_root=framework_root,
    )
    packs_root = get_global_packs_dir() if norm_scope == "global" else get_project_packs_dir(project_root)
    dst_dir = os.path.join(packs_root, target_name)

    if os.path.exists(dst_dir):
        if not force:
            raise FileExistsError(
                f"Template pack '{target_name}' already exists at {dst_dir}. Use --force to overwrite."
            )
        shutil.rmtree(dst_dir)

    os.makedirs(dst_dir, exist_ok=True)
    copied_files: List[str] = []
    for fn, src_path in sorted(resolved["files"].items()):
        if os.path.isfile(src_path):
            shutil.copy2(src_path, os.path.join(dst_dir, fn))
            copied_files.append(fn)

    eff_lang = str(language or resolved["language"] or DEFAULT_PACK_NAME).strip().lower()
    manifest_payload: Dict[str, Any] = {
        "language": eff_lang,
        "extends": resolved["name"],
        "description": description or f"Custom template pack based on '{resolved['name']}'",
    }
    if resolved["validation"]:
        manifest_payload["validation"] = resolved["validation"]

    with open(os.path.join(dst_dir, PACK_MANIFEST_FILE), "w", encoding="utf-8", newline="\n") as fh:
        yaml.safe_dump(manifest_payload, fh, default_flow_style=False, allow_unicode=True, sort_keys=False)

    return {
        "status": "success",
        "name": target_name,
        "scope": norm_scope,
        "path": os.path.abspath(dst_dir),
        "source_pack": resolved["name"],
        "language": eff_lang,
        "files_copied": copied_files,
        "count": len(copied_files),
    }


def _read_managed_marker(dst_dir: str) -> Dict[str, Any]:
    marker_path = os.path.join(dst_dir, MANAGED_MARKER_FILE)
    if not os.path.isfile(marker_path):
        return {}
    try:
        with open(marker_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_managed_marker(dst_dir: str, payload: Dict[str, Any]) -> None:
    os.makedirs(dst_dir, exist_ok=True)
    with open(os.path.join(dst_dir, MANAGED_MARKER_FILE), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)


def _remove_link_or_path(path: str) -> None:
    if is_junction_or_symlink(path):
        try:
            os.unlink(path)
            return
        except OSError:
            try:
                os.rmdir(path)
            except OSError:
                pass
            return
    if os.path.isfile(path):
        try:
            os.unlink(path)
        except OSError:
            pass
    elif os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def _link_or_copy_entry(src: str, dst: str, is_dir: bool, materialize_copies: bool) -> None:
    from ngpowers.cli.installer_links import _copy_managed_dir, create_symlink

    if materialize_copies:
        if is_dir:
            _copy_managed_dir(src, dst, kind="shared_subdir")
        else:
            if is_junction_or_symlink(dst):
                _remove_link_or_path(dst)
            os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
            shutil.copy2(src, dst)
        return

    if is_dir:
        create_symlink(src, dst, is_dir=True)
    else:
        if is_junction_or_symlink(dst):
            _remove_link_or_path(dst)
        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        shutil.copy2(src, dst)


def sync_templates_dir(
    dst_templates_dir: str,
    pack_name: str,
    project_root: Optional[str] = None,
    framework_root: Optional[str] = None,
    materialize_copies: bool = False,
) -> Dict[str, Any]:
    """
    Sync `dst_templates_dir` (e.g. `.ngpowers/templates` or `.agents/templates`) with the active pack.

    - Built-in `en` fast path: junction/symlink directly to `<framework>/templates/`.
    - Localized (`ru`), custom, or ephemeral copy path: ALWAYS unlink any junction first so
      writes never mutate `<framework>/templates/`, link/copy shared engine assets, materialize
      resolved `.md` templates, clean stale previously-managed files, and preserve custom user files.
    """
    from ngpowers.cli.installer_links import (
        _copy_managed_dir,
        _has_non_framework_entries,
        _safe_replace_dir_with_junction,
        create_symlink,
    )

    fw_root = os.path.abspath(framework_root or get_framework_root())
    src_tpl = os.path.join(fw_root, "templates")
    resolved = resolve_template_pack(
        pack_name,
        project_root=project_root,
        framework_root=fw_root,
    )

    # Fast path for built-in EN when not forced to materialize copies
    if resolved["is_pure_builtin_en"] and not materialize_copies:
        if is_junction_or_symlink(dst_templates_dir):
            create_symlink(src_tpl, dst_templates_dir, is_dir=True)
            return {"mode": "junction", "pack": resolved["name"], "language": resolved["language"], "files": len(resolved["files"])}
        if not os.path.exists(dst_templates_dir):
            create_symlink(src_tpl, dst_templates_dir, is_dir=True)
            return {"mode": "junction", "pack": resolved["name"], "language": resolved["language"], "files": len(resolved["files"])}
        prev_marker = _read_managed_marker(dst_templates_dir)
        if prev_marker.get("kind") == MANAGED_KIND_PACK:
            # Switching back from a composite pack to pure built-in EN:
            # remove managed files/shared engine links and check if user files remain.
            remove_managed_templates_dir(dst_templates_dir, src_tpl, keep_dir_if_nonempty=True)
            if not os.path.isdir(dst_templates_dir) or not os.listdir(dst_templates_dir):
                if os.path.isdir(dst_templates_dir):
                    os.rmdir(dst_templates_dir)
                create_symlink(src_tpl, dst_templates_dir, is_dir=True)
                return {"mode": "junction", "pack": resolved["name"], "language": resolved["language"], "files": len(resolved["files"])}
        elif not _has_non_framework_entries(dst_templates_dir, src_tpl):
            _safe_replace_dir_with_junction(src_tpl, dst_templates_dir)
            return {"mode": "junction", "pack": resolved["name"], "language": resolved["language"], "files": len(resolved["files"])}

    # Composite materialized pack path (NEVER write through an existing junction!)
    if is_junction_or_symlink(dst_templates_dir):
        _remove_link_or_path(dst_templates_dir)
    os.makedirs(dst_templates_dir, exist_ok=True)

    prev_marker = _read_managed_marker(dst_templates_dir)
    prev_files = set(prev_marker.get("managed_files") or []) if prev_marker.get("kind") == MANAGED_KIND_PACK else set()
    active_files = set(resolved["files"].keys())

    # Clean stale previously-managed markdown files
    for stale_fn in sorted(prev_files - active_files):
        stale_path = os.path.join(dst_templates_dir, stale_fn)
        if os.path.isfile(stale_path) or is_junction_or_symlink(stale_path):
            _remove_link_or_path(stale_path)

    # Link or copy shared engine subdirs and config files
    managed_shared_subdirs: List[str] = []
    for sub in SHARED_ENGINE_SUBDIRS:
        sub_src = os.path.join(src_tpl, sub)
        if os.path.isdir(sub_src):
            sub_dst = os.path.join(dst_templates_dir, sub)
            if materialize_copies:
                _copy_managed_dir(sub_src, sub_dst, kind="shared_subdir")
            else:
                _link_or_copy_entry(sub_src, sub_dst, is_dir=True, materialize_copies=False)
            managed_shared_subdirs.append(sub)

    managed_shared_files: List[str] = []
    for sfile in SHARED_ENGINE_FILES:
        file_src = os.path.join(src_tpl, sfile)
        if os.path.isfile(file_src):
            _link_or_copy_entry(file_src, os.path.join(dst_templates_dir, sfile), is_dir=False, materialize_copies=materialize_copies)
            managed_shared_files.append(sfile)

    # Materialize resolved markdown templates
    for fn, src_path in sorted(resolved["files"].items()):
        dst_file = os.path.join(dst_templates_dir, fn)
        if is_junction_or_symlink(dst_file):
            _remove_link_or_path(dst_file)
        shutil.copy2(src_path, dst_file)

    _write_managed_marker(
        dst_templates_dir,
        {
            "managed_by": "ngpowers",
            "kind": MANAGED_KIND_PACK,
            "pack": resolved["name"],
            "language": resolved["language"],
            "scope": resolved["scope"],
            "managed_files": sorted(active_files),
            "managed_shared_subdirs": managed_shared_subdirs,
            "managed_shared_files": managed_shared_files,
        },
    )
    return {
        "mode": "pack_copy" if materialize_copies else "pack_composite",
        "pack": resolved["name"],
        "language": resolved["language"],
        "files": len(active_files),
    }


def remove_managed_templates_dir(
    dst_templates_dir: str,
    src_templates_dir: Optional[str] = None,
    keep_dir_if_nonempty: bool = False,
) -> bool:
    """
    Safely uninstall a managed `templates_pack` directory without deleting custom user files.
    Returns True if `dst_templates_dir` was recognized as a managed pack directory.
    """
    if not os.path.isdir(dst_templates_dir) or is_junction_or_symlink(dst_templates_dir):
        return False
    marker = _read_managed_marker(dst_templates_dir)
    if marker.get("kind") != MANAGED_KIND_PACK:
        return False

    for fn in marker.get("managed_files") or []:
        p = os.path.join(dst_templates_dir, fn)
        if os.path.lexists(p) and not os.path.isdir(p):
            _remove_link_or_path(p)
    for sfile in marker.get("managed_shared_files") or SHARED_ENGINE_FILES:
        p = os.path.join(dst_templates_dir, sfile)
        if os.path.lexists(p) and not os.path.isdir(p):
            _remove_link_or_path(p)
    for sub in marker.get("managed_shared_subdirs") or SHARED_ENGINE_SUBDIRS:
        p = os.path.join(dst_templates_dir, sub)
        if is_junction_or_symlink(p):
            _remove_link_or_path(p)
        elif os.path.isdir(p):
            sub_marker = _read_managed_marker(p)
            if sub_marker.get("managed_by") == "ngpowers":
                shutil.rmtree(p, ignore_errors=True)
            elif src_templates_dir:
                from ngpowers.cli.installer_links import _has_non_framework_entries
                src_sub = os.path.join(src_templates_dir, sub)
                if os.path.isdir(src_sub) and not _has_non_framework_entries(p, src_sub):
                    shutil.rmtree(p, ignore_errors=True)

    marker_path = os.path.join(dst_templates_dir, MANAGED_MARKER_FILE)
    if os.path.isfile(marker_path):
        _remove_link_or_path(marker_path)

    if not keep_dir_if_nonempty or not os.listdir(dst_templates_dir):
        try:
            if not os.listdir(dst_templates_dir):
                os.rmdir(dst_templates_dir)
        except OSError:
            pass
    return True


def is_managed_templates_pack_dir(dst_templates_dir: str) -> bool:
    """Return True if `dst_templates_dir` is a managed materialized template pack directory."""
    if not os.path.isdir(dst_templates_dir) or is_junction_or_symlink(dst_templates_dir):
        return False
    return _read_managed_marker(dst_templates_dir).get("kind") == MANAGED_KIND_PACK


def get_active_pack_validation_rules(
    artifact_kind: str,
    project_root: Optional[str] = None,
    framework_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Return merged `validation.<artifact_kind>` overrides for the project's active template pack."""
    try:
        pack_name = resolve_template_pack_name(project_root=project_root)
        resolved = resolve_template_pack(
            pack_name,
            project_root=project_root,
            framework_root=framework_root,
        )
        rules = (resolved.get("validation") or {}).get(artifact_kind)
        return dict(rules) if isinstance(rules, dict) else {}
    except Exception:
        return {}


def apply_pack_validation_rules(
    base_keywords: Dict[str, List[str]],
    base_placeholders: List[str],
    artifact_kind: str,
    project_root: Optional[str] = None,
) -> Tuple[Dict[str, List[str]], List[str]]:
    """Merge active pack `validation.<artifact_kind>` rules into built-in EN/RU validator defaults."""
    overrides = get_active_pack_validation_rules(artifact_kind, project_root=project_root)
    if not overrides:
        return base_keywords, base_placeholders

    if overrides.get("replace_keywords") and isinstance(overrides.get("required_keywords"), dict):
        eff_keywords: Dict[str, List[str]] = {
            k: list(v) for k, v in overrides["required_keywords"].items() if isinstance(v, list)
        }
    else:
        eff_keywords = {k: list(v) for k, v in base_keywords.items()}
        extra_kw = overrides.get("required_keywords")
        if isinstance(extra_kw, dict):
            for sec, pats in extra_kw.items():
                if not isinstance(pats, list):
                    continue
                target_list = eff_keywords.setdefault(sec, [])
                for pat in pats:
                    if pat not in target_list:
                        target_list.append(pat)

    eff_placeholders = list(base_placeholders)
    for ph in overrides.get("forbidden_placeholders") or []:
        if ph not in eff_placeholders:
            eff_placeholders.append(ph)
    return eff_keywords, eff_placeholders


def validate_template_pack(
    pack_name: str,
    project_root: Optional[str] = None,
    framework_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate a template pack's manifest, inheritance chain, regex overrides, and template coverage."""
    clean_name = validate_pack_name(pack_name)
    fw_root = os.path.abspath(framework_root or get_framework_root())
    registry = discover_template_packs(project_root=project_root, framework_root=fw_root)
    resolved = resolve_template_pack(
        clean_name,
        project_root=project_root,
        framework_root=fw_root,
    )
    missing = [fn for fn in DOCUMENT_TEMPLATE_FILES if fn not in resolved["files"]]
    extra = sorted(fn for fn in resolved["files"] if fn not in DOCUMENT_TEMPLATE_FILES)
    issues: List[str] = []
    warnings: List[str] = []
    if missing:
        issues.append(f"Missing required template(s): {', '.join(missing)}")

    # Verify raw `extends` chain has no unknown parent or cycle
    visited = set()
    cursor: Optional[str] = clean_name
    while cursor:
        if cursor in visited:
            issues.append(f"Cyclic 'extends' chain detected involving '{cursor}'")
            break
        visited.add(cursor)
        parent = registry[cursor].get("extends") if cursor in registry else None
        if parent and parent not in registry:
            issues.append(f"Unknown parent pack '{parent}' referenced in 'extends' of '{cursor}'")
            break
        cursor = parent

    # Validate raw validation block schema and compile regex patterns across the inheritance chain
    for step_name in resolved["chain"]:
        meta = registry.get(step_name) or {}
        prefix = "" if step_name == clean_name else f"[inherited from '{step_name}'] "
        raw_val = meta.get("validation_raw")
        if raw_val is not None and not isinstance(raw_val, dict):
            issues.append(f"{prefix}validation must be a mapping")
            continue
        val_rules = meta.get("validation") or {}
        for kind, spec in val_rules.items():
            if not isinstance(spec, dict):
                issues.append(f"{prefix}validation.{kind} must be a mapping")
                continue
            if "required_keywords" in spec:
                req_kw = spec["required_keywords"]
                if not isinstance(req_kw, dict):
                    issues.append(f"{prefix}validation.{kind}.required_keywords must be a mapping")
                else:
                    for sec_name, pats in req_kw.items():
                        if not isinstance(pats, list):
                            issues.append(f"{prefix}validation.{kind}.required_keywords.{sec_name} must be a list")
                            continue
                        for pat in pats:
                            try:
                                re.compile(str(pat))
                            except re.error as exc:
                                issues.append(
                                    f"{prefix}Invalid regex in validation.{kind}.required_keywords.{sec_name} ('{pat}'): {exc}"
                                )
            if "forbidden_placeholders" in spec:
                fp_list = spec["forbidden_placeholders"]
                if not isinstance(fp_list, list):
                    issues.append(f"{prefix}validation.{kind}.forbidden_placeholders must be a list")
                else:
                    for ph in fp_list:
                        try:
                            re.compile(str(ph))
                        except re.error as exc:
                            issues.append(
                                f"{prefix}Invalid regex in validation.{kind}.forbidden_placeholders ('{ph}'): {exc}"
                            )

    # Warn if validating the project's active pack and profile.language mismatches pack language
    if project_root:
        try:
            from ngpowers.core.config import resolve_project_language
            active_pack = resolve_template_pack_name(project_root=project_root)
            proj_lang = resolve_project_language(project_root=project_root)
            pack_lang = str(resolved.get("language") or "").strip().lower()
            if clean_name == active_pack and pack_lang and proj_lang and pack_lang != proj_lang:
                warnings.append(
                    f"profile.language is '{proj_lang}' but active template pack '{clean_name}' declares "
                    f"language '{pack_lang}'. Run 'ngpowers templates use {proj_lang}' or align profile.language."
                )
        except Exception:
            pass

    return {
        "status": "passed" if not issues else "failed",
        "passed": not issues,
        "name": resolved["name"],
        "scope": resolved["scope"],
        "language": resolved["language"],
        "chain": resolved["chain"],
        "override_count": len(resolved["overrides"]),
        "resolved_count": len(resolved["files"]),
        "missing": missing,
        "extra": extra,
        "issues": issues,
        "warnings": warnings,
    }
