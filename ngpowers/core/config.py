#!/usr/bin/env python3
import copy
import json
import os
import re
import site
import sys
from typing import Any, Dict, Optional, Tuple
import yaml


SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

def is_junction_or_symlink(path: str) -> bool:
    """Return True when path is a symbolic link or Windows Directory Junction / reparse point."""
    if not path:
        return False
    if os.path.islink(path):
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    if sys.platform == "win32":
        try:
            st = os.lstat(path)
            if hasattr(st, "st_file_attributes") and (st.st_file_attributes & 0x400):
                return True
        except OSError:
            pass
    return False

def validate_safe_identifier(value: str, label: str = "identifier") -> str:
    """Validate an identifier so it cannot contain path traversal or shell metacharacters."""
    if not isinstance(value, str):
        raise ValueError(f"Unsafe {label}: {value!r}")
    cleaned = value.strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or ":" in cleaned
        or not SAFE_ID_RE.match(cleaned)
    ):
        raise ValueError(f"Unsafe {label}: {value!r}")
    return cleaned

def ensure_within_root(base_dir: str, candidate_path: str, label: str = "path") -> str:
    """Resolve candidate_path and verify it stays strictly within base_dir."""
    base_real = os.path.realpath(os.path.abspath(base_dir))
    cand_raw = candidate_path if os.path.isabs(candidate_path) else os.path.join(base_real, candidate_path)
    cand_real = os.path.realpath(os.path.abspath(cand_raw))
    try:
        common = os.path.commonpath([base_real, cand_real])
    except ValueError as exc:
        raise ValueError(f"Path traversal blocked for {label}: {candidate_path!r}") from exc
    if common != base_real:
        raise ValueError(f"Path traversal blocked for {label}: {candidate_path!r}")
    return cand_real

def normalize_rel_path(raw_path: str) -> str:
    """Normalize a relative POSIX path, stripping leading './' and '/' without mangling dotfiles."""
    norm = str(raw_path or "").strip().strip('"').replace("\\", "/")
    while norm.startswith("/") or norm.startswith("./"):
        norm = norm[1:] if norm.startswith("/") else norm[2:]
    return norm

def _is_framework_root(path: str) -> bool:
    """Return True when path is a valid NGPowers framework root directory."""
    if not path or not os.path.isdir(path):
        return False
    has_skills = os.path.isdir(os.path.join(path, "skills"))
    has_pkg_or_manifest = os.path.isdir(os.path.join(path, "ngpowers")) or os.path.isfile(os.path.join(path, "plugin.json"))
    return has_skills and has_pkg_or_manifest


_UVX_EPHEMERAL_SEGMENTS = (
    "/uv/archive-v",
    "/uv/builds-v",
    "/uv/environments-v",
    "/uv/cache/",
    "/uv-cache/",
    "/caches/uv/",
)


def is_ephemeral_uvx_path(path: Optional[str]) -> bool:
    """Return True when path resides inside an ephemeral `uvx` / `uv` cache directory."""
    if not path:
        return False

    raw = str(path).strip()
    if not raw:
        return False

    candidates = []
    try:
        abs_p = os.path.abspath(raw)
        candidates.append(abs_p)
        real_p = os.path.realpath(abs_p)
        if real_p != abs_p:
            candidates.append(real_p)
    except OSError:
        candidates.append(raw)

    uv_cache_dir = str(os.environ.get("UV_CACHE_DIR") or "").strip()
    cache_norm = ""
    if uv_cache_dir:
        try:
            cache_norm = os.path.normcase(os.path.realpath(os.path.abspath(uv_cache_dir)))
        except OSError:
            cache_norm = os.path.normcase(os.path.abspath(uv_cache_dir))

    for cand in candidates:
        posix_low = cand.replace("\\", "/").lower().rstrip("/")
        if any(seg in posix_low for seg in _UVX_EPHEMERAL_SEGMENTS) or posix_low.endswith(
            ("/uv/cache", "/uv-cache", "/caches/uv")
        ):
            return True
        if cache_norm:
            cand_norm = os.path.normcase(cand)
            try:
                if os.path.commonpath([cache_norm, cand_norm]) == cache_norm:
                    return True
            except ValueError:
                pass
    return False


def is_ephemeral_uvx_runtime(framework_root: Optional[str] = None) -> bool:
    """Return True when the active NGPowers CLI/framework is running from an ephemeral `uvx` cache."""
    fw_root = framework_root or get_framework_root()
    return (
        is_ephemeral_uvx_path(fw_root)
        or is_ephemeral_uvx_path(sys.prefix)
        or is_ephemeral_uvx_path(sys.executable)
    )

def get_framework_root():
    """
    Returns the canonical root directory of the NGPowers framework repository (FRAMEWORK_ROOT).
    Supports environment overrides, editable repo checkout, and wheel share/ngpowers installs.
    """
    for env_key in ("FRAMEWORK_ROOT", "NGPOWERS_ROOT"):
        env_val = os.environ.get(env_key)
        if env_val and os.path.isdir(env_val):
            cand = os.path.abspath(env_val)
            if _is_framework_root(cand):
                return cand

    # ngpowers/core/config.py sits 3 levels beneath framework root
    real_script = os.path.realpath(__file__)
    candidate = os.path.dirname(os.path.dirname(os.path.dirname(real_script)))
    if _is_framework_root(candidate):
        return candidate

    wheel_candidates = [
        os.path.join(sys.prefix, "share", "ngpowers"),
        os.path.join(sys.base_prefix, "share", "ngpowers"),
    ]
    try:
        user_base = site.getuserbase()
        if user_base:
            wheel_candidates.append(os.path.join(user_base, "share", "ngpowers"))
    except Exception:
        pass
    for wc in wheel_candidates:
        if _is_framework_root(wc):
            return os.path.abspath(wc)

    return candidate

def bootstrap_framework_paths():
    """Ensures NGPowers framework root (containing the `ngpowers` package) is on sys.path."""
    fw_root = get_framework_root()
    if os.path.isdir(os.path.join(fw_root, "ngpowers")) and fw_root not in sys.path:
        sys.path.insert(0, fw_root)
    return fw_root

def _is_configured_ngpowers_root(root_dir: str) -> bool:
    """Return True when root_dir contains an explicit NGPowers config, profile, or install manifest."""
    for env_dir in (".ngpowers", ".agents"):
        base = os.path.join(root_dir, env_dir)
        if not os.path.isdir(base):
            continue
        for marker in ("config.yml", "config.yaml", ".installed_manifest.json", "profile.yml"):
            if os.path.isfile(os.path.join(base, marker)):
                return True
    return False

def get_project_root(target_dir=None):
    """
    Resolves the root directory of the active user project (PROJECT_ROOT).
    Never uses __file__ so that external projects at any nesting depth do not conflict with FRAMEWORK_ROOT.
    Prioritizes explicit .ngpowers / .agents markers before falling back to .git / service_spec.md.
    """
    if target_dir and os.path.exists(target_dir):
        start_dir = os.path.abspath(target_dir)
        if os.path.isfile(start_dir):
            start_dir = os.path.dirname(start_dir)
    elif os.environ.get("PROJECT_ROOT") and os.path.exists(os.environ["PROJECT_ROOT"]):
        return os.path.abspath(os.environ["PROJECT_ROOT"])
    else:
        start_dir = os.path.abspath(os.getcwd())

    if os.path.basename(start_dir) in (".ngpowers", ".agents"):
        start_dir = os.path.dirname(start_dir)

    home_norm = os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    start_norm = os.path.normcase(os.path.abspath(start_dir))
    ngp_home_env = os.environ.get("NGPOWERS_HOME")
    ngp_home_norm = os.path.normcase(os.path.abspath(ngp_home_env)) if ngp_home_env else ""

    # Pass 1: Prioritize NGPowers installation markers (.ngpowers or .agents).
    # Ignore $HOME/.ngpowers and $NGPOWERS_HOME when resolving a nested project root.
    # If the nearest marker is unconfigured (e.g. child `.agents/skills` or stray `.ngpowers/state.db`),
    # prefer an enclosing configured polyrepo workspace root if one exists.
    marker_candidates = []
    curr = start_dir
    while curr != os.path.dirname(curr):
        curr_norm = os.path.normcase(os.path.abspath(curr))
        skip_global_home = (curr_norm == home_norm and start_norm != home_norm)
        if ngp_home_norm and start_norm != curr_norm:
            cand_ngp = os.path.normcase(os.path.abspath(os.path.join(curr, ".ngpowers")))
            if cand_ngp == ngp_home_norm:
                skip_global_home = True
        if not skip_global_home:
            if os.path.exists(os.path.join(curr, ".ngpowers")) or os.path.exists(os.path.join(curr, ".agents")):
                marker_candidates.append(curr)
        curr = os.path.dirname(curr)

    if marker_candidates:
        nearest = marker_candidates[0]
        if _is_configured_ngpowers_root(nearest):
            return nearest
        for ancestor in marker_candidates[1:]:
            if _is_configured_ngpowers_root(ancestor):
                return ancestor
        return nearest

    # Pass 2: Fallback to repository/spec markers for uninitialized projects
    curr = start_dir
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, "service_spec.md")) or os.path.exists(os.path.join(curr, ".git")):
            return curr
        curr = os.path.dirname(curr)

    return start_dir

def resolve_project_root_from_db(db_path=None, target_dir=None):
    """Safely resolves PROJECT_ROOT from a state.db file path without fragile '..' traversal."""
    if db_path:
        abs_db = os.path.abspath(db_path)
        db_dir = os.path.dirname(abs_db)
        if os.path.basename(db_dir) in (".ngpowers", ".agents"):
            return os.path.dirname(db_dir)
        return get_project_root(db_dir)
    return get_project_root(target_dir)

def resolve_config_path(project_root=None):
    if not project_root:
        project_root = get_project_root()
    candidates = [
        os.path.join(project_root, ".ngpowers", "config.yml"),
        os.path.join(project_root, ".agents", "config.yml"),
        os.path.join(project_root, ".ngpowers", "config.yaml"),
        os.path.join(project_root, ".agents", "config.yaml"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return candidates[0]

def _deep_merge(defaults, override):
    """Recursively merges override dict into a copy of defaults dict."""
    merged = {}
    for k, v in defaults.items():
        if isinstance(v, dict) and isinstance(override.get(k), dict):
            merged[k] = _deep_merge(v, override[k])
        elif k in override:
            merged[k] = override[k]
        else:
            merged[k] = v
    for k, v in override.items():
        if k not in merged:
            merged[k] = v
    return merged

_TEMPLATE_DEFAULT_CONFIG_CACHE: Optional[Dict[str, Any]] = None

def get_default_config():
    """Returns canonical NGPowers default configuration sourced from templates/config.yml (SSOT)."""
    global _TEMPLATE_DEFAULT_CONFIG_CACHE
    if _TEMPLATE_DEFAULT_CONFIG_CACHE is None:
        base = _build_fallback_default_config()
        try:
            tmpl_path = os.path.join(get_framework_root(), "templates", "config.yml")
            if os.path.isfile(tmpl_path):
                with open(tmpl_path, "r", encoding="utf-8") as f:
                    tmpl_data = yaml.safe_load(f) or {}
                if isinstance(tmpl_data, dict):
                    tmpl_clean = {k: v for k, v in tmpl_data.items() if k != "components"}
                    # Keep project.name as Unknown by default unless overridden in user config
                    if isinstance(tmpl_clean.get("project"), dict):
                        tmpl_clean["project"] = dict(tmpl_clean["project"])
                        tmpl_clean["project"]["name"] = base["project"]["name"]
                    base = _deep_merge(base, tmpl_clean)
        except Exception:
            pass
        _TEMPLATE_DEFAULT_CONFIG_CACHE = base
    return copy.deepcopy(_TEMPLATE_DEFAULT_CONFIG_CACHE)

def load_config(project_root=None):
    if not project_root:
        project_root = get_project_root()
    config_path = resolve_config_path(project_root)
    default_config = get_default_config()

    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                if isinstance(data, dict):
                    merged = _deep_merge(default_config, data)
                    # Backward compatibility: sync legacy documentation.mode == separate_repo into specs.store
                    doc_mode = merged.get("documentation", {}).get("mode")
                    store_cfg = merged.get("specs", {}).get("store", {})
                    if doc_mode == "separate_repo" and store_cfg.get("mode") == "local":
                        store_cfg["mode"] = "separate_repo"
                    # Backward compatibility: sync legacy git.tracker_prefix into tracker.default_prefix when tracker.default_prefix is omitted
                    raw_git_prefix = str((data.get("git") or {}).get("tracker_prefix") or "").strip()
                    raw_tracker = data.get("tracker") if isinstance(data.get("tracker"), dict) else {}
                    if raw_git_prefix and not raw_tracker.get("default_prefix"):
                        merged.setdefault("tracker", {})["default_prefix"] = raw_git_prefix.upper()
                    elif raw_tracker.get("default_prefix") and not raw_git_prefix:
                        merged.setdefault("git", {})["tracker_prefix"] = str(raw_tracker["default_prefix"]).strip().upper()
                    return merged
        except Exception as e:
            print(f"Warning: Failed to load config from {config_path}: {e}", file=sys.stderr)
    return default_config

def load_profile(project_root=None):
    """Loads resolved modular profile merging .ngpowers/profile.yml over config.yml -> profile."""
    if not project_root:
        project_root = get_project_root()
    cfg = load_config(project_root)
    profile = dict(cfg.get("profile", {}))
    prof_path = os.path.join(project_root, ".ngpowers", "profile.yml")
    if os.path.isfile(prof_path):
        try:
            with open(prof_path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
                override = raw.get("profile", raw) if isinstance(raw, dict) else {}
                if isinstance(override, dict):
                    profile = _deep_merge(profile, override)
        except Exception:
            pass
    return profile

def resolve_project_language(project_root=None, cfg=None) -> str:
    """Resolve normalized project artifact/CLI language ('en' default, 'ru', or custom code)."""
    raw_lang = ""
    if isinstance(cfg, dict):
        prof = cfg.get("profile")
        if isinstance(prof, dict):
            raw_lang = str(prof.get("language") or "").strip()
    if not raw_lang:
        prof = load_profile(project_root)
        if isinstance(prof, dict):
            raw_lang = str(prof.get("language") or "").strip()
    if not raw_lang:
        return "en"
    norm = raw_lang.lower().replace("_", "-")
    if norm == "en" or norm.startswith("en-"):
        return "en"
    if norm == "ru" or norm.startswith("ru-"):
        return "ru"
    return norm.split("-", 1)[0]

def resolve_template_pack_name(project_root=None, cfg=None) -> str:
    """Resolve active template pack name from config.yml -> templates.pack, falling back to language."""
    loaded_cfg = cfg if isinstance(cfg, dict) else load_config(project_root)
    raw_pack = ""
    raw_cfg = _read_raw_project_config(project_root)
    raw_tpl = raw_cfg.get("templates") if isinstance(raw_cfg, dict) else None
    if isinstance(raw_tpl, dict) and str(raw_tpl.get("pack") or "").strip():
        raw_pack = str(raw_tpl["pack"]).strip()
    if not raw_pack and isinstance(loaded_cfg, dict):
        prof = loaded_cfg.get("profile") if isinstance(loaded_cfg.get("profile"), dict) else {}
        if str(prof.get("template_pack") or "").strip():
            raw_pack = str(prof["template_pack"]).strip()
    if not raw_pack:
        # Check explicit profile.language first so --lang ru or profile.language: ru defaults to 'ru' pack
        lang = resolve_project_language(project_root=project_root, cfg=loaded_cfg)
        if isinstance(raw_tpl, dict) and "pack" in raw_tpl and raw_tpl["pack"]:
            raw_pack = str(raw_tpl["pack"]).strip()
        elif lang == "ru":
            return "ru"
        elif isinstance(loaded_cfg, dict):
            tpl_cfg = loaded_cfg.get("templates")
            if isinstance(tpl_cfg, dict) and str(tpl_cfg.get("pack") or "").strip():
                raw_pack = str(tpl_cfg["pack"]).strip()
    return raw_pack or "en"


def dump_project_config_yaml(cfg_data: Dict[str, Any]) -> str:
    """Serialize project config.yml keeping concise inline guidance for `templates.pack`."""
    raw = yaml.dump(cfg_data, default_flow_style=False, allow_unicode=True, sort_keys=False)
    hint = (
        "# Template packs: built-in (en | ru), project (.ngpowers/template-packs/<custom_name>/),\n"
        "# or global (~/.ngpowers/template-packs/<custom_name>/). Copy & rename a pack folder or run\n"
        "# `ngpowers templates fork en custom_name --scope project|global`, then set:\n"
        "#   pack: \"custom_name\"\n"
    )
    if re.search(r"^templates:\s*$", raw, re.MULTILINE):
        raw = re.sub(r"^(templates:\s*$)", hint + r"\1", raw, count=1, flags=re.MULTILINE)
    return raw

def get_user_config_dir(env: Optional[Dict[str, str]] = None) -> str:
    """Resolve the user-global config/cache directory (`NGPOWERS_CACHE_DIR` -> `$XDG_CONFIG_HOME/ngpowers` -> `~/.config/ngpowers`)."""
    e = env if env is not None else os.environ
    override = str(e.get("NGPOWERS_CACHE_DIR") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    xdg = str(e.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return os.path.abspath(os.path.join(os.path.expanduser(xdg), "ngpowers"))
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".config", "ngpowers"))

def load_user_config(env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Load optional user-global YAML config from `<user_config_dir>/config.yml` (fail-open)."""
    cfg_path = os.path.join(get_user_config_dir(env=env), "config.yml")
    if not os.path.isfile(cfg_path):
        return {}
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}

def load_user_network_config(env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Return the `network` block from user-global `<user_config_dir>/config.yml`."""
    net = load_user_config(env=env).get("network")
    return net if isinstance(net, dict) else {}

def load_user_telemetry_config(env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Return the `telemetry` block from user-global `<user_config_dir>/config.yml`."""
    tel = load_user_config(env=env).get("telemetry")
    return tel if isinstance(tel, dict) else {}

def _read_raw_project_config(project_root=None) -> Dict[str, Any]:
    """Read raw project config.yml without merged defaults so explicit overrides can be distinguished."""
    root = project_root or get_project_root()
    cfg_path = resolve_config_path(root)
    if not os.path.isfile(cfg_path):
        return {}
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}

def _merge_explicit_section(section_name: str, project_root=None, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Merge default section <- user-global config <- explicitly configured project section."""
    defaults = get_default_config().get(section_name)
    base = copy.deepcopy(defaults) if isinstance(defaults, dict) else {}
    user_sec = load_user_config(env=env).get(section_name)
    if isinstance(user_sec, dict):
        base = _deep_merge(base, user_sec)
    proj_sec = _read_raw_project_config(project_root).get(section_name)
    if isinstance(proj_sec, dict):
        base = _deep_merge(base, proj_sec)
    return base

def get_network_config(project_root=None, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Return resolved `network` settings preserving user-global values when project keys are omitted."""
    return _merge_explicit_section("network", project_root=project_root, env=env)

def get_telemetry_config(project_root=None, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Return resolved `telemetry` settings where explicit machine-level opt-outs stay sticky."""
    merged = _merge_explicit_section("telemetry", project_root=project_root, env=env)
    user_tel = load_user_telemetry_config(env=env)
    for opt_key in ("enabled", "local_enabled", "remote_enabled"):
        if user_tel.get(opt_key) is False:
            merged[opt_key] = False
    return merged

def get_updates_config(project_root=None, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Return resolved `updates` settings merging user-global and explicit project overrides."""
    return _merge_explicit_section("updates", project_root=project_root, env=env)

def get_governance_config(project_root=None):
    return load_config(project_root).get("governance", {})

def get_pslc_config(project_root=None):
    return load_config(project_root).get("pslc", {})

def get_pslc_ci_config(project_root=None) -> Dict[str, Any]:
    """Return resolved `pslc.ci` configuration block."""
    pslc = get_pslc_config(project_root)
    ci = pslc.get("ci") if isinstance(pslc, dict) else None
    return dict(ci) if isinstance(ci, dict) else {}

def resolve_runtime_mode(project_root=None, env: str = "prod") -> str:
    """Resolve effective runtime mode: `pslc.environments.<env>.runtime_mode` -> `pslc.runtime.mode`."""
    pslc = get_pslc_config(project_root)
    if not isinstance(pslc, dict):
        return ""
    envs = pslc.get("environments") if isinstance(pslc.get("environments"), dict) else {}
    env_cfg = envs.get(str(env or "").strip().lower()) if isinstance(envs, dict) else None
    if isinstance(env_cfg, dict):
        override = str(env_cfg.get("runtime_mode") or "").strip().lower()
        if override:
            return override
    runtime_cfg = pslc.get("runtime") if isinstance(pslc.get("runtime"), dict) else {}
    return str(runtime_cfg.get("mode") or "").strip().lower()

def get_all_runtime_modes(project_root=None) -> set:
    """Return the set of all configured runtime modes across default and per-environment overrides."""
    pslc = get_pslc_config(project_root)
    modes = set()
    if not isinstance(pslc, dict):
        return modes
    runtime_cfg = pslc.get("runtime") if isinstance(pslc.get("runtime"), dict) else {}
    base_mode = str(runtime_cfg.get("mode") or "").strip().lower()
    if base_mode:
        modes.add(base_mode)
    envs = pslc.get("environments") if isinstance(pslc.get("environments"), dict) else {}
    for env_cfg in envs.values():
        if isinstance(env_cfg, dict):
            ov = str(env_cfg.get("runtime_mode") or "").strip().lower()
            if ov:
                modes.add(ov)
    return modes

def get_observability_config(project_root=None):
    return load_config(project_root).get("observability", {})

def get_product_config(project_root=None):
    return load_config(project_root).get("product", {})

def get_security_config(project_root=None):
    return load_config(project_root).get("security", {})

def get_tracker_config(project_root=None):
    """Return resolved tracker configuration with legacy git.tracker_prefix fallback."""
    cfg = load_config(project_root)
    tracker_cfg = dict(cfg.get("tracker") or {})
    git_prefix = str((cfg.get("git") or {}).get("tracker_prefix") or "").strip().upper()
    if not str(tracker_cfg.get("default_prefix") or "").strip():
        tracker_cfg["default_prefix"] = git_prefix or "NGP"
    else:
        tracker_cfg["default_prefix"] = str(tracker_cfg["default_prefix"]).strip().upper()
    tracker_cfg.setdefault("mode", "local_ephemeral")
    tracker_cfg.setdefault("commit_id_policy", "optional")
    tracker_cfg.setdefault("legacy_prefixes", [])
    tracker_cfg.setdefault("external_system", "")
    return tracker_cfg

def resolve_tracker_prefix(project_root=None, service_id=None):
    """Resolve the tracker prefix for a component/service or project default."""
    cfg = load_config(project_root)
    if service_id:
        comps = cfg.get("components") or {}
        if isinstance(comps, dict):
            svc_norm = str(service_id).strip().lower()
            meta = comps.get(service_id)
            if not isinstance(meta, dict):
                for cname, cmeta in comps.items():
                    if str(cname).strip().lower() == svc_norm and isinstance(cmeta, dict):
                        meta = cmeta
                        break
            if isinstance(meta, dict):
                comp_prefix = str(meta.get("tracker_prefix") or "").strip().upper()
                if comp_prefix:
                    return comp_prefix
    tracker_cfg = get_tracker_config(project_root)
    return str(tracker_cfg.get("default_prefix") or "NGP").strip().upper() or "NGP"

def get_all_configured_prefixes(project_root=None):
    """Return deduplicated list of all active and legacy tracker prefixes configured in the project."""
    cfg = load_config(project_root)
    tracker_cfg = get_tracker_config(project_root)
    seen = []

    def _add(val):
        clean = str(val or "").strip().upper()
        if clean and clean not in seen:
            seen.append(clean)

    _add(tracker_cfg.get("default_prefix"))
    _add((cfg.get("git") or {}).get("tracker_prefix"))
    for lp in (tracker_cfg.get("legacy_prefixes") or []):
        _add(lp)
    comps = cfg.get("components") or {}
    if isinstance(comps, dict):
        for cmeta in comps.values():
            if isinstance(cmeta, dict):
                _add(cmeta.get("tracker_prefix"))
    if not seen:
        seen.append("NGP")
    return seen

def get_specs_config(project_root=None):
    return load_config(project_root).get("specs", {})

def get_target_branch(project_root=None, component=None):
    if not project_root:
        project_root = get_project_root()
    cfg = load_config(project_root)
    if component:
        comps = cfg.get("components") or {}
        comp_cfg = {}
        if isinstance(comps, dict):
            comp_cfg = comps.get(component, {}) or {}
        elif isinstance(comps, list):
            for item in comps:
                if isinstance(item, dict) and str(item.get("name") or item.get("id") or "") == str(component):
                    comp_cfg = item
                    break
        if isinstance(comp_cfg, dict) and comp_cfg.get("target_branch"):
            return comp_cfg["target_branch"]
    git_cfg = cfg.get("git", {})
    configured = git_cfg.get("target_branch") or cfg.get("target_branch")
    if configured and configured != "main":
        return configured
    # If config has default "main" (or unset), verify against actual repository branch
    try:
        from ngpowers.cli.profile_manager import _detect_default_git_branch
        detected = _detect_default_git_branch(project_root)
        if detected:
            return detected
    except Exception:
        pass
    return configured or "main"

def get_git_strategy(project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    return git_cfg.get("strategy", "tracker_based")

def should_use_pull_requests(project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    strategy = git_cfg.get("strategy", "tracker_based")
    if strategy == "single_branch":
        return False
    return git_cfg.get("use_pull_requests", True)

def get_docs_config(project_root=None):
    cfg = load_config(project_root)
    return cfg.get("documentation", {
        "root_dir": "docs",
        "active_dir": "docs/active",
        "epics_dir": "docs/epics",
        "archive_dir": "docs/archive",
        "mode": "local",
        "repo_url": "",
    })

def get_docs_path(doc_type="active", project_root=None):
    if not project_root:
        project_root = get_project_root()
    cfg = load_config(project_root)
    docs_cfg = cfg.get("documentation", {})
    if doc_type == "archive":
        rel = docs_cfg.get("archive_dir", "docs/archive")
    elif doc_type == "epics":
        rel = docs_cfg.get("epics_dir", "docs/epics")
    elif doc_type == "active":
        rel = docs_cfg.get("active_dir", "docs/active")
    else:
        rel = docs_cfg.get("root_dir", "docs")

    store_cfg = cfg.get("specs", {}).get("store", {})
    if store_cfg.get("mode") == "separate_repo" or docs_cfg.get("mode") == "separate_repo":
        store_name = store_cfg.get("name") or ""
        try:
            from ngpowers.specs.spec_store import resolve_store_path
            store_root = resolve_store_path(store_name, project_root=project_root)
            if store_root and os.path.isdir(store_root):
                return os.path.abspath(os.path.join(store_root, rel))
        except Exception:
            pass
        repo_url = docs_cfg.get("repo_url") or ""
        if repo_url and os.path.isdir(os.path.join(project_root, repo_url)):
            return os.path.abspath(os.path.join(project_root, repo_url, rel))

    return os.path.abspath(os.path.join(project_root, rel))

def extract_task_frontmatter(task_file: str) -> Dict[str, Any]:
    """Parse optional YAML frontmatter from a task.md file, returning an empty dict on absence or error."""
    if not task_file or not os.path.isfile(task_file):
        return {}
    try:
        with open(task_file, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(4096)
        m = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", head, re.DOTALL)
        if not m:
            return {}
        loaded = yaml.safe_load(m.group(1))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}

def resolve_task_source_spec(
    artifact_dir: str,
    project_root: Optional[str] = None,
    task_id: Optional[str] = None,
    db: Any = None,
) -> Optional[str]:
    """Resolve the upstream epic subtask spec path from state.db (sdd_spec_id) or task.md frontmatter."""
    raw_spec = ""
    if db is not None and task_id:
        try:
            row = db.run_query(
                "SELECT sdd_spec_id FROM tasks WHERE task_id = ? LIMIT 1;",
                (task_id,),
                fetch_all=False,
            )
            if row and row[0]:
                raw_spec = str(row[0]).strip()
        except Exception:
            raw_spec = ""

    if not raw_spec and artifact_dir:
        base_dir = artifact_dir
        if not os.path.isabs(base_dir) and project_root:
            base_dir = os.path.join(project_root, base_dir)
        fm = extract_task_frontmatter(os.path.join(base_dir, "task.md"))
        raw_spec = str(fm.get("source_spec") or "").strip()

    if not raw_spec:
        return None
    if raw_spec.startswith("file:///"):
        raw_spec = raw_spec[len("file:///"):]
    return raw_spec.replace("\\", "/")

DELTA_TAG_CANONICAL_MAP: Dict[str, str] = {
    "ADDED": "ADDED",
    "ADD": "ADDED",
    "NEW": "ADDED",  # legacy fallback alias; canonical NGPowers marker is [ADDED]
    "MODIFIED": "MODIFIED",
    "MOD": "MODIFIED",
    "REMOVED": "REMOVED",
    "REM": "REMOVED",
    "DELETED": "REMOVED",  # legacy fallback alias; canonical NGPowers marker is [REMOVED]
    "DEL": "REMOVED",
}

DELTA_TAG_LINE_RE = re.compile(
    r"^\s*(?:(?:[-*]|\d+\.)\s+(?:`?\[[ xX/]\]`?\s+)?)?\*{0,2}\[(?P<tag>ADDED|ADD|NEW|MODIFIED|MOD|REMOVED|REM|DELETED|DEL)\]:?\*{0,2}\s*:?\s*(?P<body>.*)$",
    re.IGNORECASE,
)

def parse_delta_tag_line(line: str) -> Optional[Tuple[str, str]]:
    """Parse a Delta Specs line into `(canonical_action, body_text)`.

    Canonical actions are `"ADDED"`, `"MODIFIED"`, and `"REMOVED"`.
    Short forms (`[ADD]`, `[MOD]`, `[REM]`) and legacy aliases (`[NEW]`, `[DELETED]`, `[DEL]`)
    normalize to canonical actions so preflight, coder compliance, and spec sync stay aligned.
    """
    m = DELTA_TAG_LINE_RE.match(line or "")
    if not m:
        return None
    canonical = DELTA_TAG_CANONICAL_MAP.get(m.group("tag").upper())
    if not canonical:
        return None
    return canonical, m.group("body").strip()

def find_epic_subtask_spec_by_task_id(task_id: str, project_root: Optional[str] = None) -> Optional[str]:
    """Scan `<epics_dir>/*/tasks/` for a subtask markdown spec matching `<task_id>`."""
    clean_id = str(task_id or "").strip()
    if not clean_id:
        return None
    root = project_root or get_project_root()
    epics_base = get_docs_path("epics", root)
    if not os.path.isdir(epics_base):
        return None

    low_id = clean_id.lower()
    for epic_entry in sorted(os.listdir(epics_base)):
        tasks_dir = os.path.join(epics_base, epic_entry, "tasks")
        if not os.path.isdir(tasks_dir):
            continue
        for fname in sorted(os.listdir(tasks_dir)):
            if not fname.lower().endswith(".md"):
                continue
            stem = os.path.splitext(fname)[0].lower()
            if stem == low_id or stem.startswith(f"{low_id}_") or stem.startswith(f"{low_id}-"):
                return os.path.join(tasks_dir, fname)
    return None

def format_branch_name(task_id, description="", change_type="feature", external_key="", project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    tracker_cfg = get_tracker_config(project_root)
    strategy = git_cfg.get("strategy", "tracker_based")
    prefixes = git_cfg.get("branch_prefixes", {})
    prefix = prefixes.get(change_type, "")

    clean_desc = description.lower().replace(" ", "-").replace("_", "-") if description else ""
    policy = str(tracker_cfg.get("commit_id_policy") or "optional").strip().lower()
    ext_val = str(external_key or "").strip()
    effective_id = ext_val or str(task_id or "").strip()
    if policy == "none" or (policy == "external_only" and not ext_val):
        effective_id = ""

    if strategy == "github_flow" or strategy == "gitflow":
        return f"{prefix}{clean_desc or (effective_id.lower() if effective_id else 'update')}"
    elif strategy == "single_branch":
        return get_target_branch(project_root)
    else:  # tracker_based default
        if not effective_id:
            return f"{prefix}{clean_desc}" if clean_desc else str(task_id or "feat")
        branch_tpl = str(git_cfg.get("branch_template") or "{tracker_id}_{description}")
        if not clean_desc:
            return effective_id
        try:
            rendered = branch_tpl.format(tracker_id=effective_id, description=clean_desc)
            return rendered.strip("_-/ ") or effective_id
        except Exception:
            return f"{effective_id}_{clean_desc}"

def format_commit_message(task_id, description="", external_key="", project_root=None):
    """Format a Git commit message honoring tracker.commit_id_policy."""
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    tracker_cfg = get_tracker_config(project_root)
    policy = str(tracker_cfg.get("commit_id_policy") or "optional").strip().lower()
    desc = str(description or "").strip()
    ext_val = str(external_key or "").strip()
    effective_id = ext_val or str(task_id or "").strip()

    if policy == "none" or (policy == "external_only" and not ext_val) or not effective_id:
        return desc or effective_id
    commit_tpl = str(git_cfg.get("commit_template") or "{tracker_id}: {description}")
    try:
        return commit_tpl.format(tracker_id=effective_id, description=desc).strip()
    except Exception:
        return f"{effective_id}: {desc}" if desc else effective_id

def get_events_config(project_root=None):
    """Returns the merged `events` configuration block with defaults applied."""
    cfg = load_config(project_root)
    events = cfg.get("events")
    return events if isinstance(events, dict) else get_default_config()["events"]


def get_board_config(project_root=None):
    """Returns the merged `board` configuration block with defaults applied."""
    cfg = load_config(project_root)
    board = cfg.get("board")
    return board if isinstance(board, dict) else get_default_config()["board"]

_NODE_MODULES_MODE_ALIASES = {
    "auto": "auto",
    "isolate": "isolate",
    "isolated": "isolate",
    "clone": "isolate",
    "cow": "cow",
    "hardlink": "hardlink",
    "copy": "copy",
    "offline_install": "offline_install",
    "offline": "offline_install",
    "symlink": "symlink",
    "junction": "symlink",
    "skip": "skip",
    "none": "skip",
    "off": "skip",
}

def normalize_node_modules_mode(raw_mode) -> str:
    """Normalize worktrees.node_modules_mode configuration values to canonical names."""
    key = str(raw_mode or "auto").strip().lower()
    return _NODE_MODULES_MODE_ALIASES.get(key, "auto")

_PYTHON_VENV_MODE_ALIASES = {
    "auto": "auto",
    "symlink": "symlink",
    "junction": "symlink",
    "off": "off",
    "none": "off",
    "skip": "off",
    "false": "off",
}

def normalize_python_venv_mode(raw_mode) -> str:
    """Normalize worktrees.python_venv_mode configuration values to canonical names."""
    if raw_mode is False:
        return "off"
    if raw_mode is None or raw_mode is True:
        return "auto"
    key = str(raw_mode).strip().lower()
    if not key:
        return "off"
    return _PYTHON_VENV_MODE_ALIASES.get(key, "auto")

def get_worktree_settings(project_root=None):
    """Return resolved worktree settings (`mandatory`, `workspace_dir`, `workspace_dir_rel`, `node_modules_mode`, `cargo_target_dir`, `python_venv_mode`) from config.yml."""
    root_abs = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root_abs)
    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    mandatory = bool(wt_cfg.get("mandatory", True))
    raw_ws = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces").strip() or ".ngpowers/workspaces"
    ws_abs = os.path.abspath(raw_ws if os.path.isabs(raw_ws) else os.path.join(root_abs, raw_ws))
    nm_mode = normalize_node_modules_mode(wt_cfg.get("node_modules_mode", "auto"))
    raw_cargo = wt_cfg.get("cargo_target_dir", "auto")
    cargo_mode = "off" if raw_cargo is False else (str(raw_cargo or "auto").strip() or "auto")
    venv_mode = normalize_python_venv_mode(wt_cfg.get("python_venv_mode", "auto"))
    return {
        "mandatory": mandatory,
        "workspace_dir": ws_abs,
        "workspace_dir_rel": raw_ws.replace("\\", "/").rstrip("/"),
        "node_modules_mode": nm_mode,
        "cargo_target_dir": cargo_mode,
        "python_venv_mode": venv_mode,
    }

from ngpowers.core.config_migration import (
    _SEMVER_RE,
    _build_fallback_default_config,
    bump_framework_version,
    find_missing_config_keys,
    get_framework_version,
    migrate_project_config,
)
from ngpowers.core.workspace_discovery import (
    AGENT_ENV_DIRS,
    _API_E2E_IMPORT_RE,
    _API_E2E_PKG_MAP,
    _GENERIC_BASE_BRANCHES,
    _JS_UNIT_PKG_MAP,
    _STRICT_WORKSPACE_INDEX_MARKERS,
    _TIER_SCAN_SKIP_DIRS,
    _UI_E2E_IMPORT_RE,
    _UI_E2E_PKG_MAP,
    _WORKSPACE_INDEX_MARKERS,
    _git_branch_exists,
    _git_stdout,
    _is_within_dir,
    _read_head_text,
    _resolve_external_workspace_root,
    _strip_jsonc_comments_and_trailing_commas,
    discover_code_workspace_folders,
    discover_git_repos,
    discover_split_workspace_roots,
    find_git_repo_root,
    find_git_root,
    find_task_worktrees,
    get_component_scope,
    get_component_spec,
    get_component_test_roots,
    get_components,
    get_e2e_test_roots,
    get_external_test_roots,
    inspect_testing_tier_path,
    is_task_branch_merged,
    is_workspace_master_index,
    list_repo_worktrees,
    read_worktree_task_manifest,
    detect_component_languages,
    detect_directory_languages,
    resolve_component_paths,
    resolve_repo_target_branch,
    resolve_task_components_and_repos,
    resolve_task_verification_targets,
    resolve_testing_tiers,
)


_STRICT_BOOL_CONFIG_KEYS = frozenset({
    "telemetry.enabled",
    "telemetry.local_enabled",
    "telemetry.remote_enabled",
    "telemetry.mandatory",
})
_VALID_MIRROR_MODES = frozenset({"auto", "dev", "ru", "off"})


def _parse_strict_bool(raw_value: Any, key_name: str) -> bool:
    if isinstance(raw_value, bool):
        return raw_value
    norm = str(raw_value).strip().lower()
    if norm in ("true", "yes", "on", "1"):
        return True
    if norm in ("false", "no", "off", "0"):
        return False
    raise ValueError(f"Invalid boolean value for '{key_name}': {raw_value!r}. Expected true|false.")


def _parse_cli_config_value(raw_value: str):
    norm = str(raw_value).strip().lower()
    if norm in ("true", "yes", "on"):
        return True
    if norm in ("false", "no", "off"):
        return False
    if norm in ("null", "none"):
        return None
    try:
        return int(raw_value)
    except ValueError:
        return str(raw_value)


def _atomic_write_config_text(cfg_path: str, text: str, private: bool = False) -> None:
    parent = os.path.dirname(os.path.abspath(cfg_path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{cfg_path}.{os.getpid()}.tmp"
    if private:
        fd = os.open(tmp_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    else:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    os.replace(tmp_path, cfg_path)


def set_config_value(
    key_path: str,
    raw_value: str,
    project_root: Optional[str] = None,
    *,
    global_scope: bool = False,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Update a dotted key in project `.ngpowers/config.yml` or user-global `<user_config_dir>/config.yml`."""
    parts = [p.strip() for p in str(key_path or "").split(".") if p.strip()]
    if not parts:
        raise ValueError("Config key path must not be empty.")
    canonical_key = ".".join(parts)

    if canonical_key == "network.mirror":
        mode_val = str(raw_value).strip().lower()
        if mode_val not in _VALID_MIRROR_MODES:
            raise ValueError(
                f"Invalid value for 'network.mirror': {raw_value!r}. Expected one of: auto, dev, ru, off."
            )
        parsed_val: Any = mode_val
    elif canonical_key in _STRICT_BOOL_CONFIG_KEYS:
        parsed_val = _parse_strict_bool(raw_value, canonical_key)
    else:
        parsed_val = _parse_cli_config_value(raw_value)

    if global_scope:
        cfg_path = os.path.join(get_user_config_dir(env=env), "config.yml")
    else:
        root = os.path.abspath(project_root or get_project_root())
        cfg_path = os.path.join(root, ".ngpowers", "config.yml")

    if not os.path.isfile(cfg_path):
        raw_cfg: Dict[str, Any] = {}
    else:
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
            raw_cfg = loaded if isinstance(loaded, dict) else {}
        except Exception:
            raw_cfg = {}

    cursor = raw_cfg
    for part in parts[:-1]:
        nxt = cursor.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cursor[part] = nxt
        cursor = nxt
    cursor[parts[-1]] = parsed_val

    rendered = dump_project_config_yaml(raw_cfg)
    _atomic_write_config_text(cfg_path, rendered, private=global_scope)
    return {
        "status": "ok",
        "scope": "global" if global_scope else "project",
        "key": canonical_key,
        "value": parsed_val,
        "path": cfg_path,
    }


def get_config_value(
    key_path: str,
    project_root: Optional[str] = None,
    *,
    global_scope: bool = False,
    env: Optional[Dict[str, str]] = None,
) -> Any:
    """Resolve a dotted key from merged project config (or user-global config when global_scope=True)."""
    parts = [p.strip() for p in str(key_path or "").split(".") if p.strip()]
    if global_scope:
        cfg: Any = load_user_config(env=env)
    elif len(parts) >= 1 and parts[0] == "telemetry":
        cfg = {"telemetry": get_telemetry_config(project_root or get_project_root(), env=env)}
    elif len(parts) >= 1 and parts[0] == "network":
        cfg = {"network": get_network_config(project_root or get_project_root(), env=env)}
    else:
        cfg = load_config(project_root or get_project_root())
    cursor: Any = cfg
    for part in parts:
        if isinstance(cursor, dict) and part in cursor:
            cursor = cursor[part]
        else:
            return None
    return cursor


def main() -> None:
    import argparse
    argv = sys.argv[1:]
    subcmd = argv[0] if argv and not argv[0].startswith("-") else "show"

    if subcmd == "set":
        parser = argparse.ArgumentParser(prog="ngpowers config set")
        parser.add_argument("key", help="Dotted config key (e.g. telemetry.remote_enabled)")
        parser.add_argument("value", help="Value (true|false|auto|dev|ru|off|string|int)")
        parser.add_argument("--global", dest="global_scope", action="store_true", help="Write to user-global config.yml")
        parser.add_argument("--project-root", "--dir", dest="project_root", default=None)
        parser.add_argument("--json", action="store_true")
        args = parser.parse_args(argv[1:])
        try:
            res = set_config_value(
                args.key,
                args.value,
                project_root=args.project_root,
                global_scope=args.global_scope,
            )
        except ValueError as exc:
            print(f"[Error] {exc}", file=sys.stderr)
            sys.exit(2)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Set {res['key']} = {res['value']} in {res['path']}")
        return

    if subcmd == "get":
        parser = argparse.ArgumentParser(prog="ngpowers config get")
        parser.add_argument("key", help="Dotted config key")
        parser.add_argument("--global", dest="global_scope", action="store_true", help="Read from user-global config.yml")
        parser.add_argument("--project-root", "--dir", dest="project_root", default=None)
        parser.add_argument("--json", action="store_true")
        args = parser.parse_args(argv[1:])
        val = get_config_value(args.key, project_root=args.project_root, global_scope=args.global_scope)
        if args.json:
            print(json.dumps({"key": args.key, "value": val}, indent=2, ensure_ascii=False))
        else:
            print(val if val is not None else "")
        return

    parser = argparse.ArgumentParser(prog="ngpowers config", description="Inspect or update NGPowers config")
    parser.add_argument("--global", dest="global_scope", action="store_true", help="Show user-global config.yml")
    parser.add_argument("--project-root", "--dir", dest="project_root", default=None)
    parser.add_argument("--json", action="store_true")
    rest = argv[1:] if argv and argv[0] == "show" else argv
    args = parser.parse_args(rest)
    cfg = load_user_config() if args.global_scope else load_config(args.project_root or get_project_root())
    print(json.dumps(cfg, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
