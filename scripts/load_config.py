#!/usr/bin/env python3
import os
import sys
import yaml

def get_project_root():
    # 1. Environment variable override
    if os.environ.get("PROJECT_ROOT") and os.path.exists(os.environ["PROJECT_ROOT"]):
        return os.path.abspath(os.environ["PROJECT_ROOT"])

    # 2. Path relative to location of this script (.agents/scripts/../../)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    script_based_root = os.path.abspath(os.path.join(script_dir, "..", ".."))
    if (os.path.exists(os.path.join(script_based_root, ".ngpowers")) or 
        os.path.exists(os.path.join(script_based_root, ".agents")) or 
        os.path.exists(os.path.join(script_based_root, "service_spec.md"))):
        return script_based_root

    # 3. Walk up from current working directory
    curr = os.getcwd()
    while curr != os.path.dirname(curr):
        if (os.path.exists(os.path.join(curr, ".ngpowers")) or 
            os.path.exists(os.path.join(curr, ".agents")) or 
            os.path.exists(os.path.join(curr, "service_spec.md")) or 
            os.path.exists(os.path.join(curr, ".git"))):
            return curr
        curr = os.path.dirname(curr)

    return script_based_root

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

if __name__ == "__main__":
    print(yaml.dump(load_config(), default_flow_style=False))


