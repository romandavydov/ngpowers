#!/usr/bin/env python3
"""CLI for managing built-in EN/RU and custom project/global template packs."""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional
import yaml

from ngpowers.core.config import (
    get_framework_root,
    get_project_root,
    load_config,
    load_profile,
    resolve_config_path,
    resolve_project_language,
    resolve_template_pack_name,
)
from ngpowers.core.template_packs import (
    discover_template_packs,
    fork_template_pack,
    get_global_packs_dir,
    get_project_packs_dir,
    resolve_template_pack,
    sync_templates_dir,
    validate_template_pack,
)


def _sync_active_pack_targets(
    target_dir: str,
    pack_name: str,
    framework_root: str,
    materialize_copies: bool = False,
) -> List[str]:
    from ngpowers.cli.installer_links import SUPPORTED_ENVS, _load_manifest, get_ngpowers_home
    from ngpowers.core.config import is_ephemeral_uvx_runtime

    eff_copy = materialize_copies or is_ephemeral_uvx_runtime(framework_root)
    synced: List[str] = []
    ng_dir = os.path.join(target_dir, ".ngpowers")
    if os.path.isdir(ng_dir):
        dst_ng_tpl = os.path.join(ng_dir, "templates")
        sync_templates_dir(
            dst_ng_tpl,
            pack_name,
            project_root=target_dir,
            framework_root=framework_root,
            materialize_copies=eff_copy,
        )
        synced.append(dst_ng_tpl)

    manifest = _load_manifest(ng_dir)
    if manifest.get("install_scope") == "global":
        resolved_scope = resolve_template_pack(
            pack_name, project_root=target_dir, framework_root=framework_root
        )["scope"]
        if resolved_scope in ("builtin", "global"):
            ng_home_tpl = os.path.join(get_ngpowers_home(), "templates")
            sync_templates_dir(
                ng_home_tpl,
                pack_name,
                project_root=target_dir,
                framework_root=framework_root,
                materialize_copies=eff_copy,
            )
            synced.append(ng_home_tpl)

    managed_envs = list(manifest.get("managed_envs") or [])
    for env_key in managed_envs:
        info = SUPPORTED_ENVS.get(env_key)
        if not info or env_key == "vscode":
            continue
        env_dir = os.path.join(target_dir, info["dir"])
        if os.path.isdir(env_dir):
            dst_env_tpl = os.path.join(env_dir, "templates")
            sync_templates_dir(
                dst_env_tpl,
                pack_name,
                project_root=target_dir,
                framework_root=framework_root,
                materialize_copies=eff_copy,
            )
            synced.append(dst_env_tpl)
    return synced


def _cmd_list(args: argparse.Namespace) -> int:
    target_dir = os.path.abspath(args.dir or get_project_root())
    fw_root = get_framework_root()
    packs = discover_template_packs(project_root=target_dir, framework_root=fw_root)
    active_pack = resolve_template_pack_name(project_root=target_dir)
    active_lang = resolve_project_language(project_root=target_dir)
    items = []
    for name in sorted(packs.keys()):
        meta = dict(packs[name])
        meta["active"] = (name == active_pack)
        items.append(meta)

    payload = {
        "status": "success",
        "active_pack": active_pack,
        "active_language": active_lang,
        "project_packs_dir": get_project_packs_dir(target_dir),
        "global_packs_dir": get_global_packs_dir(),
        "packs": items,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"Active template pack: {active_pack} (language: {active_lang})")
    print(f"Project packs dir   : {payload['project_packs_dir']}")
    print(f"Global packs dir    : {payload['global_packs_dir']}\n")
    print(f"{'ACTIVE':<6} {'NAME':<24} {'SCOPE':<8} {'LANG':<6} {'EXTENDS':<10} {'FILES':<6} DESCRIPTION")
    for it in items:
        mark = "*" if it["active"] else ""
        ext = it.get("extends") or "-"
        shadow = f" (shadows: {','.join(it['shadowed_scopes'])})" if it.get("shadowed_scopes") else ""
        print(
            f"{mark:<6} {it['name']:<24} {it['scope']:<8} {it['language']:<6} {ext:<10} "
            f"{len(it['overrides']):<6} {it.get('description', '')}{shadow}"
        )
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    target_dir = os.path.abspath(args.dir or get_project_root())
    fw_root = get_framework_root()
    try:
        resolved = resolve_template_pack(args.name, project_root=target_dir, framework_root=fw_root)
    except ValueError as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"status": "success", **resolved}, indent=2, ensure_ascii=False))
        return 0

    print(f"Pack     : {resolved['name']} ({resolved['scope']})")
    print(f"Path     : {resolved['path']}")
    print(f"Language : {resolved['language']}")
    print(f"Chain    : {' -> '.join(resolved['chain'])}")
    print(f"Overrides: {len(resolved['overrides'])} file(s)")
    print(f"Resolved : {len(resolved['files'])} file(s)")
    if resolved.get("description"):
        print(f"About    : {resolved['description']}")
    return 0


def _cmd_fork(args: argparse.Namespace) -> int:
    target_dir = os.path.abspath(args.dir or get_project_root())
    fw_root = get_framework_root()
    try:
        res = fork_template_pack(
            source_pack=args.source,
            new_name=args.new_name,
            scope=args.scope,
            project_root=target_dir,
            framework_root=fw_root,
            language=args.lang,
            force=args.force,
        )
    except (ValueError, FileExistsError) as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    print(f"[OK] Forked '{res['source_pack']}' -> '{res['name']}' ({res['scope']} scope)")
    print(f"     Path : {res['path']}")
    print(f"     Files: {res['count']} copied (language={res['language']})")
    print(f"     Tip  : Edit any .md files (or copy & rename this folder) then run:")
    print(f"            ngpowers templates use {res['name']}")
    return 0


def _cmd_use(args: argparse.Namespace) -> int:
    target_dir = os.path.abspath(args.dir or get_project_root())
    fw_root = get_framework_root()
    try:
        resolved = resolve_template_pack(args.name, project_root=target_dir, framework_root=fw_root)
    except ValueError as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    cfg_path = resolve_config_path(target_dir)
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    cfg_data = load_config(target_dir)
    eff_lang = str(args.lang or resolved["language"] or "en").strip().lower()
    cfg_data.setdefault("templates", {})["pack"] = resolved["name"]
    cfg_data.setdefault("profile", {})["language"] = eff_lang
    from ngpowers.core.config import dump_project_config_yaml
    with open(cfg_path, "w", encoding="utf-8") as fh:
        fh.write(dump_project_config_yaml(cfg_data))

    prof_path = os.path.join(target_dir, ".ngpowers", "profile.yml")
    if os.path.isfile(prof_path):
        try:
            with open(prof_path, "r", encoding="utf-8") as fh:
                prof_raw = yaml.safe_load(fh) or {}
            if isinstance(prof_raw, dict):
                if isinstance(prof_raw.get("profile"), dict):
                    prof_raw["profile"]["language"] = eff_lang
                else:
                    prof_raw["language"] = eff_lang
                with open(prof_path, "w", encoding="utf-8") as fh:
                    yaml.dump(prof_raw, fh, default_flow_style=False, allow_unicode=True, sort_keys=False)
        except (OSError, yaml.YAMLError):
            pass

    synced_dirs = _sync_active_pack_targets(target_dir, resolved["name"], fw_root)

    # Refresh entry doc block if present so agents pick up updated language/pack immediately
    try:
        from ngpowers.cli.installer_adapters import render_entry_doc_block, upsert_entry_doc
        from ngpowers.cli.installer_links import _load_manifest

        manifest = _load_manifest(os.path.join(target_dir, ".ngpowers"))
        prof_eff = load_profile(target_dir)
        block = render_entry_doc_block(target_dir, cfg_data, prof_eff)
        for doc_rel in manifest.get("managed_docs") or []:
            doc_abs = os.path.join(target_dir, doc_rel)
            if os.path.isfile(doc_abs):
                upsert_entry_doc(doc_abs, block)
    except Exception:
        pass

    payload = {
        "status": "success",
        "pack": resolved["name"],
        "scope": resolved["scope"],
        "language": eff_lang,
        "synced_dirs": synced_dirs,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"[OK] Active template pack set to '{resolved['name']}' (scope={resolved['scope']}, language={eff_lang})")
    for d in synced_dirs:
        print(f"     Synced: {d}")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    target_dir = os.path.abspath(args.dir or get_project_root())
    fw_root = get_framework_root()
    if args.name:
        names = [args.name]
    else:
        names = sorted(discover_template_packs(project_root=target_dir, framework_root=fw_root).keys())

    results = []
    all_passed = True
    for name in names:
        try:
            res = validate_template_pack(name, project_root=target_dir, framework_root=fw_root)
        except ValueError as exc:
            res = {"status": "failed", "passed": False, "name": name, "issues": [str(exc)]}
        results.append(res)
        if not res["passed"]:
            all_passed = False

    payload = {"status": "passed" if all_passed else "failed", "passed": all_passed, "results": results}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0 if all_passed else 1

    for res in results:
        tag = "OK" if res["passed"] else "FAIL"
        chain_str = " -> ".join(res.get("chain") or [])
        print(f"[{tag}] {res['name']} (scope={res.get('scope', '?')}, lang={res.get('language', '?')}, chain={chain_str})")
        for iss in res.get("issues") or []:
            print(f"       - {iss}")
        for warn in res.get("warnings") or []:
            print(f"       ! [WARN] {warn}")
    return 0 if all_passed else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ngpowers templates",
        description="Manage built-in EN/RU and custom project/global template packs.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_list = sub.add_parser("list", help="List available built-in, global, and project template packs")
    p_list.add_argument("--dir", default=None, help="Project directory")
    p_list.add_argument("--json", action="store_true", help="Output as JSON")

    p_show = sub.add_parser("show", help="Show resolved inheritance chain and files for a template pack")
    p_show.add_argument("name", help="Template pack name")
    p_show.add_argument("--dir", default=None, help="Project directory")
    p_show.add_argument("--json", action="store_true", help="Output as JSON")

    p_fork = sub.add_parser("fork", help="Copy a template pack into project or global scope for customization")
    p_fork.add_argument("source", help="Source pack name (e.g. en, ru, or custom pack)")
    p_fork.add_argument("new_name", help="New pack directory name")
    p_fork.add_argument("--scope", choices=["project", "global"], default="project", help="Target scope")
    p_fork.add_argument("--lang", default=None, help="Override language metadata in pack.yml")
    p_fork.add_argument("--dir", default=None, help="Project directory")
    p_fork.add_argument("--force", action="store_true", help="Overwrite target pack if it already exists")
    p_fork.add_argument("--json", action="store_true", help="Output as JSON")

    p_use = sub.add_parser("use", help="Activate a template pack for this project and re-sync templates")
    p_use.add_argument("name", help="Template pack name to activate")
    p_use.add_argument("--lang", default=None, help="Explicitly override profile.language")
    p_use.add_argument("--dir", default=None, help="Project directory")
    p_use.add_argument("--json", action="store_true", help="Output as JSON")

    p_val = sub.add_parser("validate", help="Validate one or all discovered template packs")
    p_val.add_argument("name", nargs="?", default=None, help="Optional pack name (default: all)")
    p_val.add_argument("--dir", default=None, help="Project directory")
    p_val.add_argument("--json", action="store_true", help="Output as JSON")

    args = parser.parse_args(argv)
    dispatch = {
        "list": _cmd_list,
        "show": _cmd_show,
        "fork": _cmd_fork,
        "use": _cmd_use,
        "validate": _cmd_validate,
    }
    return dispatch[args.subcommand](args)


if __name__ == "__main__":
    raise SystemExit(main())
