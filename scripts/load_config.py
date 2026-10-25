#!/usr/bin/env python3
import os
import sys
import yaml


def get_framework_root():
    """
    Returns the canonical root directory of the NGPowers framework repository (FRAMEWORK_ROOT).
    Supports environment overrides, symlink/junction realpath resolution, and config metadata.
    """
    for env_key in ("FRAMEWORK_ROOT", "NGPOWERS_ROOT"):
        env_val = os.environ.get(env_key)
        if env_val and os.path.isdir(env_val):
            cand = os.path.abspath(env_val)
            if os.path.isdir(os.path.join(cand, "scripts")):
                return cand

    real_script = os.path.realpath(__file__)
    candidate = os.path.dirname(os.path.dirname(real_script))
    if os.path.isdir(os.path.join(candidate, "scripts")) and os.path.isdir(os.path.join(candidate, "skills")):
        return candidate

    return candidate


def bootstrap_framework_paths():
    """Ensures NGPowers core scripts and all skill script directories are on sys.path."""
    fw_root = get_framework_root()
    core_scripts = os.path.join(fw_root, "scripts")
    if os.path.isdir(core_scripts) and core_scripts not in sys.path:
        sys.path.insert(0, core_scripts)

    skills_dir = os.path.join(fw_root, "skills")
    if os.path.isdir(skills_dir):
        for skill_name in os.listdir(skills_dir):
            skill_scripts = os.path.join(skills_dir, skill_name, "scripts")
            if os.path.isdir(skill_scripts) and skill_scripts not in sys.path:
                sys.path.insert(0, skill_scripts)
    return fw_root


bootstrap_framework_paths()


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
        return os.path.dirname(start_dir)

    # Pass 1: Prioritize NGPowers installation markers (.ngpowers or .agents)
    # This prevents nested component specs (services/foo/service_spec.md) or worktrees
    # from shadowing the actual project root where NGPowers was installed.
    curr = start_dir
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".ngpowers")) or os.path.exists(os.path.join(curr, ".agents")):
            return curr
        curr = os.path.dirname(curr)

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

def load_config(project_root=None):
    config_path = resolve_config_path(project_root)
    default_config = {
        "version": "1.0",
        "project": {"name": "Unknown", "type": "monorepo", "primary_language": "go"},
        "git": {
            "strategy": "tracker_based", # tracker_based | github_flow | gitflow | single_branch
            "target_branch": "main",
            "use_pull_requests": True,
            "branch_prefixes": {
                "feature": "feat/",
                "bugfix": "fix/",
                "hotfix": "fix/",
                "chore": "chore/"
            }
        },
        "documentation": {
            "root_dir": "docs",
            "active_dir": "docs/active",
            "epics_dir": "docs/epics",
            "archive_dir": "docs/archive",
            "mode": "local", # local | separate_repo | custom
            "repo_url": ""
        },
        "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
        "circuit_breaker": {"max_file_edits_without_check": 5, "max_triage_errors": 5}
    }

    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                if isinstance(data, dict):
                    # Deep merge defaults
                    if "git" not in data:
                        data["git"] = default_config["git"]
                    else:
                        for k, v in default_config["git"].items():
                            data["git"].setdefault(k, v)

                    if "documentation" not in data:
                        data["documentation"] = default_config["documentation"]
                    else:
                        for k, v in default_config["documentation"].items():
                            data["documentation"].setdefault(k, v)

                    return data
        except Exception as e:
            print(f"Warning: Failed to load config from {config_path}: {e}", file=sys.stderr)
    return default_config

def get_target_branch(project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    return git_cfg.get("target_branch") or cfg.get("target_branch") or "main"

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
        "repo_url": ""
    })

def get_docs_path(doc_type="active", project_root=None):
    if not project_root:
        project_root = get_project_root()
    docs_cfg = get_docs_config(project_root)
    if doc_type == "archive":
        rel = docs_cfg.get("archive_dir", "docs/archive")
    elif doc_type == "epics":
        rel = docs_cfg.get("epics_dir", "docs/epics")
    elif doc_type == "active":
        rel = docs_cfg.get("active_dir", "docs/active")
    else:
        rel = docs_cfg.get("root_dir", "docs")
    return os.path.abspath(os.path.join(project_root, rel))

def format_branch_name(task_id, description="", change_type="feature", project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    strategy = git_cfg.get("strategy", "tracker_based")
    prefixes = git_cfg.get("branch_prefixes", {})
    prefix = prefixes.get(change_type, "")

    clean_desc = description.lower().replace(" ", "-").replace("_", "-") if description else ""

    if strategy == "github_flow" or strategy == "gitflow":
        return f"{prefix}{clean_desc or task_id.lower()}"
    elif strategy == "single_branch":
        return git_cfg.get("target_branch", "main")
    else: # tracker_based default
        if clean_desc:
            return f"{task_id}_{clean_desc}"
        return task_id

def get_components(project_root=None):
    """Returns declared components map from config.yml."""
    cfg = load_config(project_root)
    return cfg.get("components", {})

def get_component_scope(component_name, project_root=None):
    """
    Computes the transitive closure of paths for a component and its declared 'depends_on' dependencies.
    Returns normalized paths relative to project root.
    """
    if not project_root:
        project_root = get_project_root()
    comps = get_components(project_root)

    visited = set()
    paths = []

    def resolve_dep(name):
        if name in visited:
            return
        visited.add(name)
        comp_data = comps.get(name, {})
        comp_path = comp_data.get("path") if isinstance(comp_data, dict) else None

        if not comp_path:
            # Check if name is already a valid relative directory
            cand = os.path.normpath(name).replace("\\", "/")
            if os.path.isdir(os.path.join(project_root, cand)):
                comp_path = cand
            else:
                for parent in ("services", "apps", "pkg", "libs"):
                    c_cand = f"{parent}/{name}"
                    if os.path.isdir(os.path.join(project_root, c_cand)):
                        comp_path = c_cand
                        break

        if comp_path:
            norm_p = os.path.normpath(comp_path).replace("\\", "/")
            if norm_p not in paths:
                paths.append(norm_p)

        # Recursively resolve depends_on
        deps = comp_data.get("depends_on", []) if isinstance(comp_data, dict) else []
        for dep in deps:
            resolve_dep(dep)

    resolve_dep(component_name)

    # If nothing resolved, fallback to component_name as directory if it exists
    if not paths and os.path.isdir(os.path.join(project_root, component_name)):
        paths.append(os.path.normpath(component_name).replace("\\", "/"))

    return paths

def get_component_spec(component_name, project_root=None):
    """Retrieves declared or inferred living spec for a component."""
    if not project_root:
        project_root = get_project_root()
    comps = get_components(project_root)
    comp_data = comps.get(component_name, {})
    if isinstance(comp_data, dict) and comp_data.get("spec"):
        cand = comp_data["spec"]
        if not os.path.isabs(cand):
            cand = os.path.join(project_root, comp_data.get("path", ""), cand)
        if os.path.isfile(cand):
            return os.path.normpath(cand)

    # Search in component paths
    scope_paths = get_component_scope(component_name, project_root)
    for p in scope_paths:
        for s_name in ("service_spec.md", "spec.md", f"{component_name}.spec.md"):
            cand = os.path.join(project_root, p, s_name)
            if os.path.isfile(cand):
                return os.path.normpath(cand)

    return None

if __name__ == "__main__":
    print(yaml.dump(load_config(), default_flow_style=False))


