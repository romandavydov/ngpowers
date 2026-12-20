#!/usr/bin/env python3
"""
profile_manager.py - Modular pack selector, repo auto-scanner, and skill catalog resolver for NGPowers v2.0.
Resolves enabled skills, MCP profiles (pdlc | pslc | e2e), presets, and persisted .ngpowers/profile.yml state.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional
import yaml

from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    bootstrap_framework_paths,
    discover_code_workspace_folders,
    find_git_root,
    get_framework_root,
    get_project_root,
    load_config,
    load_profile,
    resolve_component_paths,
)

bootstrap_framework_paths()

DEPTH_ORDER = {"lite": 1, "standard": 2, "strict": 3}
AUTONOMY_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3, "R4": 4, "R5": 5}

PRESETS: Dict[str, Dict[str, Any]] = {
    "pdlc-lite": {
        "lifecycle_scope": "pdlc",
        "pdlc_subscope": "all",
        "pdlc_depth": "lite",
        "org_mode": "solo",
        "fail_mode": "open",
        "worktrees_mandatory": False,
    },
    "pdlc-standard": {
        "lifecycle_scope": "pdlc",
        "pdlc_subscope": "all",
        "pdlc_depth": "standard",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": True,
    },
    "pdlc-strict": {
        "lifecycle_scope": "pdlc",
        "pdlc_subscope": "all",
        "pdlc_depth": "strict",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": True,
        "telemetry_mandatory": True,
    },
    "pdlc-discovery": {
        "lifecycle_scope": "pdlc",
        "pdlc_subscope": "discovery",
        "pdlc_depth": "standard",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": False,
    },
    "pdlc-delivery": {
        "lifecycle_scope": "pdlc",
        "pdlc_subscope": "delivery",
        "pdlc_depth": "standard",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": True,
    },
    "pslc-advisory": {
        "lifecycle_scope": "pslc",
        "pslc_autonomy": "R1",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": False,
    },
    "pslc-supervised": {
        "lifecycle_scope": "pslc",
        "pslc_autonomy": "R2",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": False,
    },
    "pslc-autonomous": {
        "lifecycle_scope": "pslc",
        "pslc_autonomy": "R4",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": False,
    },
    "e2e-standard": {
        "lifecycle_scope": "e2e",
        "pdlc_subscope": "all",
        "pdlc_depth": "standard",
        "pslc_autonomy": "R2",
        "bridge_transport": "local_db",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": True,
    },
    "e2e-strict": {
        "lifecycle_scope": "e2e",
        "pdlc_subscope": "all",
        "pdlc_depth": "strict",
        "pslc_autonomy": "R3",
        "bridge_transport": "local_db",
        "org_mode": "small_team",
        "fail_mode": "closed",
        "worktrees_mandatory": True,
        "telemetry_mandatory": True,
    },
}

IDE_DIR_MAP = {
    "cursor": ".cursor",
    "antigravity": ".agents",
    "claude": ".claude",
    "windsurf": ".windsurf",
    "opencode": ".opencode",
    "qwen": ".qwen",
    "vscode": ".vscode",
    "gigacode": ".gigacode",
}


def load_skill_catalog(framework_root: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    fw_root = framework_root or get_framework_root()
    cat_path = os.path.join(fw_root, "skills", "catalog.yml")
    if not os.path.isfile(cat_path):
        return {}
    with open(cat_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data.get("skills", {}) if isinstance(data, dict) else {}


_REPO_SCAN_SKIP_DIRS = {
    ".git", "node_modules", "vendor", "target", "dist", "build", ".venv",
    "bin", "obj", "__pycache__", ".pytest_cache",
} | set(AGENT_ENV_DIRS)


def _detect_git_branch_in_dir(repo_dir: str) -> Optional[str]:
    """Detects canonical base branch (develop, master, main, etc.) of a single Git repository."""
    if not os.path.exists(os.path.join(repo_dir, ".git")):
        return None
    try:
        # 1. Check origin/HEAD symbolic ref
        res = subprocess.run(
            ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().split("/")[-1]

        # 2. Check git config init.defaultBranch if matching local branch exists
        res_Local = subprocess.run(
            ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        local_branches = [b.strip() for b in (res_Local.stdout or "").splitlines() if b.strip()]
        local_set = set(local_branches)

        # 3. Check current checked-out branch if it is a standard base branch
        res_head = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        head_branch = res_head.stdout.strip() if res_head.returncode == 0 else ""
        if head_branch in ("develop", "dev", "master", "main", "trunk"):
            return head_branch

        for candidate in ("develop", "master", "main", "trunk", "dev"):
            if candidate in local_set:
                return candidate

        if head_branch and head_branch != "HEAD":
            return head_branch
        if local_branches:
            return local_branches[0]
    except Exception:
        pass
    return None


def _detect_default_git_branch(project_root: str, extra_branches: Optional[Dict[str, str]] = None) -> str:
    direct = _detect_git_branch_in_dir(project_root)
    if direct:
        return direct
    # Multi-repo / polyrepo workspace fallback: inspect child git repos at depth 1 and depth 2
    branch_counts: Dict[str, int] = {}
    try:
        for entry in sorted(os.listdir(project_root)):
            if entry.startswith(".") or entry in _REPO_SCAN_SKIP_DIRS:
                continue
            sub1 = os.path.join(project_root, entry)
            if not os.path.isdir(sub1):
                continue
            b1 = _detect_git_branch_in_dir(sub1)
            if b1:
                branch_counts[b1] = branch_counts.get(b1, 0) + 1
                continue
            for sub_entry in sorted(os.listdir(sub1)):
                if sub_entry.startswith(".") or sub_entry in _REPO_SCAN_SKIP_DIRS:
                    continue
                sub2 = os.path.join(sub1, sub_entry)
                if os.path.isdir(sub2):
                    b2 = _detect_git_branch_in_dir(sub2)
                    if b2:
                        branch_counts[b2] = branch_counts.get(b2, 0) + 1
    except Exception:
        pass
    if not branch_counts:
        candidate_branches = extra_branches
        if candidate_branches is None:
            candidate_branches = {}
            for comp in resolve_component_paths(project_root):
                comp_abs = comp["abs_path"]
                if os.path.isdir(comp_abs):
                    g_root = find_git_root(comp_abs, project_root)
                    if g_root:
                        b = _detect_git_branch_in_dir(g_root)
                        if b:
                            candidate_branches[comp["raw_path"]] = b
            for wf in discover_code_workspace_folders(project_root):
                w_abs = wf["abs_path"]
                if os.path.isdir(w_abs):
                    g_root = find_git_root(w_abs, project_root)
                    if g_root:
                        b = _detect_git_branch_in_dir(g_root)
                        if b:
                            candidate_branches.setdefault(wf["raw_path"], b)
        for b in (candidate_branches or {}).values():
            if b:
                branch_counts[b] = branch_counts.get(b, 0) + 1
    if branch_counts:
        return sorted(branch_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return "main"


_FRONTEND_FRAMEWORK_PKGS = frozenset({
    "react", "next", "vue", "nuxt", "@angular/core", "svelte",
    "@sveltejs/kit", "vite", "astro", "solid-js",
})

_UI_E2E_PROFILE_PKGS = {
    "@playwright/test": "playwright",
    "playwright": "playwright",
    "playwright-core": "playwright",
    "cypress": "cypress",
    "webdriverio": "webdriverio",
    "@wdio/cli": "webdriverio",
    "@wdio/local-runner": "webdriverio",
    "puppeteer": "puppeteer",
    "puppeteer-core": "puppeteer",
    "selenium-webdriver": "selenium",
    "testcafe": "testcafe",
    "nightwatch": "nightwatch",
}


def _record_testing_candidate(
    candidates: Optional[Dict[str, List[Dict[str, Any]]]],
    tier_key: str,
    rel_path: str,
    frameworks: List[str],
    embedded_in_frontend: bool = False,
    component_name: Optional[str] = None,
) -> None:
    if candidates is None or not rel_path:
        return
    bucket = candidates.setdefault(tier_key, [])
    norm_rel = rel_path.replace("\\", "/").strip("/") or "."
    for existing in bucket:
        if existing.get("path") == norm_rel:
            merged_fw = sorted(set(existing.get("frameworks") or []) | set(frameworks))
            existing["frameworks"] = merged_fw
            if embedded_in_frontend:
                existing["embedded_in_frontend"] = True
            if component_name and not existing.get("component"):
                existing["component"] = component_name
            return
    bucket.append({
        "path": norm_rel,
        "frameworks": sorted(set(frameworks)),
        "embedded_in_frontend": bool(embedded_in_frontend),
        "component": component_name,
    })


def _scan_tree_for_profile(
    scan_root: str,
    rel_prefix: str,
    stacks: set,
    detected_testing: Dict[str, bool],
    repo_branches: Dict[str, str],
    visited_dirs: set,
    skip_dirs: set,
    detect_child_git: bool = False,
    detected_testing_paths: Optional[Dict[str, str]] = None,
    detected_testing_candidates: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    component_name: Optional[str] = None,
) -> tuple:
    """Scans a directory tree (up to depth 4) for stacks, tests, specs, and child git repos."""
    found_git = False
    found_specs = False
    root_has_frontend = False
    for dirpath, dirnames, filenames in os.walk(scan_root):
        visited_dirs.add(os.path.normcase(os.path.abspath(dirpath)))
        rel_dir = os.path.relpath(dirpath, scan_root).replace("\\", "/") if dirpath != scan_root else "."
        rel_depth = rel_dir.count("/") + 1 if rel_dir != "." else 0
        if detect_child_git and 1 <= rel_depth <= 2 and (".git" in dirnames or ".git" in filenames):
            b = _detect_git_branch_in_dir(dirpath)
            if b:
                repo_branches[rel_dir] = b
                found_git = True
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        if rel_depth > 4:
            dirnames[:] = []
            continue
        effective_rel = rel_dir if not rel_prefix else (rel_prefix if rel_dir == "." else f"{rel_prefix}/{rel_dir}")
        low_rel_dir = effective_rel.lower()
        dir_segs = low_rel_dir.split("/")
        in_api_e2e_dir = any(seg in dir_segs for seg in ("e2e", "api-e2e", "integration", "qaapi"))
        if any(seg in dir_segs for seg in ("e2e", "api-e2e", "integration")):
            detected_testing["api_e2e"] = True
            if detected_testing_paths is not None and not detected_testing_paths.get("api_e2e"):
                detected_testing_paths["api_e2e"] = effective_rel
        dir_has_frontend = False
        dir_ui_fws: set[str] = set()
        dir_api_fws: set[str] = set()
        for fn in filenames:
            low = fn.lower()
            if (
                low.endswith("_test.go")
                or low.endswith(".test.ts")
                or low.endswith(".test.tsx")
                or low.endswith(".spec.ts")
                or low.endswith(".spec.tsx")
                or (low.startswith("test_") and low.endswith(".py"))
                or low.endswith("tests.cs")
                or low == "verifyharness.cs"
            ):
                detected_testing["unit"] = True
            if low.endswith("_test.go") and in_api_e2e_dir:
                dir_api_fws.add("gotest")
            if low.endswith((".api.spec.ts", ".api.spec.js")):
                dir_api_fws.add("playwright")
            if low.startswith("playwright.config."):
                dir_ui_fws.add("playwright")
            elif low.startswith("cypress.config.") or low == "cypress.json":
                dir_ui_fws.add("cypress")
            elif low.startswith("wdio.conf."):
                dir_ui_fws.add("webdriverio")
            elif low.endswith(".spec.ts") and "e2e" in low_rel_dir:
                dir_ui_fws.add("playwright")

            if low in ("go.mod", "go.work"):
                stacks.add("go")
            elif low == "cargo.toml":
                stacks.add("rust")
            elif low.endswith(".csproj") or low.endswith(".sln") or low.endswith(".slnx"):
                stacks.add("csharp")
            elif low == "package.json":
                stacks.add("frontend")
                try:
                    with open(os.path.join(dirpath, fn), "r", encoding="utf-8", errors="ignore") as pf:
                        pkg_data = json.load(pf)
                    if isinstance(pkg_data, dict):
                        dep_keys: set[str] = set()
                        for sec in ("dependencies", "devDependencies"):
                            sec_val = pkg_data.get(sec)
                            if isinstance(sec_val, dict):
                                dep_keys.update(str(k).strip().lower() for k in sec_val.keys())
                        if dep_keys & _FRONTEND_FRAMEWORK_PKGS:
                            dir_has_frontend = True
                            if rel_dir == ".":
                                root_has_frontend = True
                        for dep_k in dep_keys:
                            if dep_k in _UI_E2E_PROFILE_PKGS:
                                fw_name = _UI_E2E_PROFILE_PKGS[dep_k]
                                dir_ui_fws.add(fw_name)
                                if fw_name == "playwright":
                                    stacks.add("playwright-e2e")
                            if dep_k in ("supertest", "pactum", "frisby"):
                                dir_api_fws.add(dep_k)
                except Exception:
                    pass
            elif low in ("pyproject.toml", "requirements.txt"):
                stacks.add("python")
            elif low.endswith(".sql"):
                stacks.add("sql")
            elif low.endswith(".spec.md") or low == "service_spec.md":
                found_specs = True

        if dir_ui_fws:
            detected_testing["ui_e2e"] = True
            if detected_testing_paths is not None and not detected_testing_paths.get("ui_e2e"):
                detected_testing_paths["ui_e2e"] = effective_rel
            _record_testing_candidate(
                detected_testing_candidates,
                "ui_e2e",
                effective_rel,
                sorted(dir_ui_fws),
                embedded_in_frontend=(dir_has_frontend or root_has_frontend),
                component_name=component_name,
            )
        if dir_api_fws:
            detected_testing["api_e2e"] = True
            _record_testing_candidate(
                detected_testing_candidates,
                "api_e2e",
                effective_rel,
                sorted(dir_api_fws),
                embedded_in_frontend=False,
                component_name=component_name,
            )
    return found_git, found_specs


_K8S_MANIFEST_RE = re.compile(r"^\s*kind\s*:\s*(Deployment|StatefulSet|DaemonSet|HelmRelease|Application)\b", re.MULTILINE)
_K8S_NS_RE = re.compile(r"^\s*namespace\s*:\s*([A-Za-z0-9][A-Za-z0-9._-]{0,62})", re.MULTILINE)
_SWARM_DEPLOY_RE = re.compile(r"^\s+deploy\s*:\s*$", re.MULTILINE)
_SWARM_KEYS_RE = re.compile(r"^\s+(replicas|update_config|placement|restart_policy)\s*:", re.MULTILINE)
_STATEFUL_IMAGE_RE = re.compile(r"\b(postgres(?:ql)?|redis|mysql|mariadb|mongo(?:db)?|minio|kafka|rabbitmq|clickhouse|nats)\b", re.IGNORECASE)
_PSLC_HOOK_RE = re.compile(r"ngpowers\s+(change\s+(assess|pre-deploy|post-deploy|verify-deploy)|bridge\s+publish-readiness)", re.IGNORECASE)


def detect_runtime_topology(project_root: Optional[str] = None) -> Dict[str, Any]:
    """
    Zero-touch operational runtime & deploy/CI scanner for AI-PSLC onboarding.
    Detects Kubernetes, Docker Swarm, Docker Compose, Systemd/VM/Ansible, or local-only/library/CLI,
    plus existing deploy scripts, CI pipelines, protected stateful services, and Knowledge Mesh sources.
    """
    root = os.path.abspath(project_root or get_project_root())
    modes_found = set()
    evidence: Dict[str, List[str]] = {
        "kubernetes": [],
        "docker_swarm": [],
        "docker_compose": [],
        "systemd": [],
    }
    namespaces = set()
    compose_files: List[str] = []
    stack_files: List[str] = []
    protected_hints = set()
    deploy_files: List[str] = []
    ci_files: List[str] = []
    unintegrated_deploy_files: List[str] = []
    knowledge_sources: List[str] = []

    scan_roots = [(root, "")]
    seen_roots = {os.path.normcase(root)}
    for comp in resolve_component_paths(root):
        c_abs = comp["abs_path"]
        c_norm = os.path.normcase(c_abs)
        if os.path.isdir(c_abs) and c_norm not in seen_roots:
            seen_roots.add(c_norm)
            scan_roots.append((c_abs, comp["raw_path"]))
    for wf in discover_code_workspace_folders(root):
        w_abs = wf["abs_path"]
        w_norm = os.path.normcase(w_abs)
        if os.path.isdir(w_abs) and w_norm not in seen_roots:
            seen_roots.add(w_norm)
            scan_roots.append((w_abs, wf["raw_path"]))

    def _safe_read(path: str, max_bytes: int = 32768) -> str:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read(max_bytes)
        except OSError:
            return ""

    for base_dir, rel_prefix in scan_roots:
        for dirpath, dirnames, filenames in os.walk(base_dir):
            rel_dir = os.path.relpath(dirpath, base_dir).replace("\\", "/") if dirpath != base_dir else "."
            rel_depth = rel_dir.count("/") + 1 if rel_dir != "." else 0
            # Allow scanning .github/workflows while skipping other dot-env/build folders
            dirnames[:] = [
                d for d in sorted(dirnames)
                if d not in _REPO_SCAN_SKIP_DIRS and (not d.startswith(".") or d == ".github")
            ]
            if rel_depth > 4:
                dirnames[:] = []
                continue

            eff_dir = rel_dir if not rel_prefix else (rel_prefix if rel_dir == "." else f"{rel_prefix}/{rel_dir}")
            dir_segs = [s.lower() for s in eff_dir.split("/") if s and s != "."]

            for fn in sorted(filenames):
                low = fn.lower()
                abs_f = os.path.join(dirpath, fn)
                rel_f = fn if eff_dir == "." else f"{eff_dir}/{fn}"

                # Knowledge Mesh candidate docs
                if low in ("agents.md", "claude.md", "gemini.md", "readme.md", "deployment.md", "troubleshooting.md", "runbook.md"):
                    if rel_depth <= 1:
                        knowledge_sources.append(rel_f)
                elif any(seg in ("runbooks", "ops", "postmortems", "adr") for seg in dir_segs) and low.endswith(".md"):
                    knowledge_sources.append(rel_f)

                # CI pipelines
                if (".github" in dir_segs and "workflows" in dir_segs and low.endswith((".yml", ".yaml"))) or low == ".gitlab-ci.yml":
                    ci_files.append(rel_f)
                    txt = _safe_read(abs_f)
                    if not _PSLC_HOOK_RE.search(txt):
                        unintegrated_deploy_files.append(rel_f)
                    if "kubectl" in txt or "helm " in txt:
                        modes_found.add("kubernetes")
                        evidence["kubernetes"].append(rel_f)
                    if "docker stack deploy" in txt:
                        modes_found.add("docker_swarm")
                        evidence["docker_swarm"].append(rel_f)
                    if "systemctl" in txt:
                        modes_found.add("systemd")
                        evidence["systemd"].append(rel_f)

                # Deploy scripts & Makefile
                is_deploy_script = (
                    (low.startswith(("deploy", "release")) and low.endswith((".ps1", ".sh")))
                    or (low in ("makefile", "taskfile.yml", "taskfile.yaml", "justfile") and rel_depth <= 1)
                )
                if is_deploy_script:
                    txt = _safe_read(abs_f)
                    has_deploy_target = low.startswith(("deploy", "release")) or bool(re.search(r"^(deploy|release)\s*:", txt, re.MULTILINE))
                    if has_deploy_target:
                        deploy_files.append(rel_f)
                        if not _PSLC_HOOK_RE.search(txt):
                            unintegrated_deploy_files.append(rel_f)
                        if "kubectl" in txt or "helm " in txt:
                            modes_found.add("kubernetes")
                            evidence["kubernetes"].append(rel_f)
                        if "docker stack deploy" in txt or "docker service " in txt:
                            modes_found.add("docker_swarm")
                            evidence["docker_swarm"].append(rel_f)
                        if "docker compose" in txt or "docker-compose" in txt:
                            modes_found.add("docker_compose")
                            evidence["docker_compose"].append(rel_f)
                        if "systemctl" in txt or "ansible-playbook" in txt:
                            modes_found.add("systemd")
                            evidence["systemd"].append(rel_f)

                # Kubernetes / Helm / Kustomize / ArgoCD
                if low in ("chart.yaml", "kustomization.yaml", "kustomization.yml") or any(
                    seg in ("k8s", "kubernetes", "helm", "charts", "argocd") for seg in dir_segs
                ):
                    if low.endswith((".yml", ".yaml")):
                        modes_found.add("kubernetes")
                        evidence["kubernetes"].append(rel_f)
                        txt = _safe_read(abs_f)
                        for m in _K8S_NS_RE.findall(txt):
                            if m not in ("default", "kube-system"):
                                namespaces.add(m)
                        for img_m in _STATEFUL_IMAGE_RE.findall(txt):
                            protected_hints.add(img_m.lower())
                elif low.endswith((".yml", ".yaml")) and any(seg in ("deploy", "infra", "manifests") for seg in dir_segs):
                    txt = _safe_read(abs_f, 16384)
                    if _K8S_MANIFEST_RE.search(txt):
                        modes_found.add("kubernetes")
                        evidence["kubernetes"].append(rel_f)
                        for m in _K8S_NS_RE.findall(txt):
                            if m not in ("default", "kube-system"):
                                namespaces.add(m)

                # Docker Swarm stack files
                if (low.startswith(("docker-stack", "stack")) and low.endswith((".yml", ".yaml"))):
                    modes_found.add("docker_swarm")
                    evidence["docker_swarm"].append(rel_f)
                    stack_files.append(rel_f)
                    txt = _safe_read(abs_f)
                    for img_m in _STATEFUL_IMAGE_RE.findall(txt):
                        protected_hints.add(img_m.lower())

                # Docker Compose files (also check for Swarm deploy: keys)
                if (low.startswith("docker-compose") or low in ("compose.yml", "compose.yaml")) and low.endswith((".yml", ".yaml")):
                    txt = _safe_read(abs_f)
                    for img_m in _STATEFUL_IMAGE_RE.findall(txt):
                        protected_hints.add(img_m.lower())
                    if _SWARM_DEPLOY_RE.search(txt) and _SWARM_KEYS_RE.search(txt):
                        modes_found.add("docker_swarm")
                        evidence["docker_swarm"].append(rel_f)
                        stack_files.append(rel_f)
                    else:
                        modes_found.add("docker_compose")
                        evidence["docker_compose"].append(rel_f)
                        compose_files.append(rel_f)

                # Systemd / Ansible
                if low.endswith(".service") or (any(seg in ("systemd", "ansible") for seg in dir_segs) and low.endswith((".yml", ".yaml", ".service", ".ini"))):
                    modes_found.add("systemd")
                    evidence["systemd"].append(rel_f)

    # Check .ngpowers/policies/*.yml as deterministic knowledge sources
    pol_dir = os.path.join(root, ".ngpowers", "policies")
    if os.path.isdir(pol_dir):
        for fn in sorted(os.listdir(pol_dir)):
            if fn.endswith((".yml", ".yaml")):
                knowledge_sources.append(f".ngpowers/policies/{fn}")

    # Priority: kubernetes > docker_swarm > docker_compose > systemd > local_only
    priority = ("kubernetes", "docker_swarm", "docker_compose", "systemd")
    primary_mode = next((m for m in priority if m in modes_found), "local_only")
    detected_modes = sorted(modes_found)
    ambiguous = len(detected_modes) > 1

    grill_me_hints: List[str] = []
    if ambiguous:
        grill_me_hints.append(
            f"Multiple runtime orchestrators detected ({', '.join(detected_modes)}); confirm production target vs local dev."
        )
    if primary_mode == "kubernetes" and not namespaces:
        grill_me_hints.append("Kubernetes detected without explicit namespace; confirm target production namespace.")
    if primary_mode == "local_only":
        grill_me_hints.append(
            "No production orchestrator (K8s/Compose/Swarm/systemd) detected; recommend pdlc-only or pslc.runtime.mode=release_artifact|local_dev."
        )

    return {
        "primary_mode": primary_mode,
        "detected_modes": detected_modes,
        "ambiguous": ambiguous,
        "namespace_hint": sorted(namespaces)[0] if namespaces else "",
        "namespaces": sorted(namespaces),
        "compose_file": sorted(compose_files)[0] if compose_files else "",
        "compose_files": sorted(compose_files),
        "stack_files": sorted(stack_files),
        "protected_process_hints": sorted(protected_hints),
        "deploy_files": sorted(set(deploy_files)),
        "ci_files": sorted(set(ci_files)),
        "unintegrated_deploy_files": sorted(set(unintegrated_deploy_files)),
        "knowledge_sources": sorted(set(knowledge_sources)),
        "recommend_pdlc_only": primary_mode == "local_only",
        "grill_me_hints": grill_me_hints,
        "evidence": {k: sorted(set(v))[:8] for k, v in evidence.items() if v},
    }


def detect_repo_profile(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Zero-touch scanner detecting languages, IDEs, specs topology, testing setup, and default git branch(es)."""
    root = os.path.abspath(project_root or get_project_root())
    stacks = set()
    ides = []
    has_git = os.path.exists(os.path.join(root, ".git"))
    has_specs = os.path.isfile(os.path.join(root, "service_spec.md"))
    repo_branches: Dict[str, str] = {}
    if has_git:
        b = _detect_git_branch_in_dir(root)
        if b:
            repo_branches["."] = b

    detected_testing = {
        "unit": False,
        "api_e2e": False,
        "ui_e2e": False,
    }
    detected_testing_paths = {
        "api_e2e": "",
        "ui_e2e": "",
    }
    detected_testing_candidates: Dict[str, List[Dict[str, Any]]] = {
        "api_e2e": [],
        "ui_e2e": [],
    }

    skip_dirs = _REPO_SCAN_SKIP_DIRS
    visited_dirs = set()
    root_git, root_specs = _scan_tree_for_profile(
        root,
        "",
        stacks,
        detected_testing,
        repo_branches,
        visited_dirs,
        skip_dirs,
        detect_child_git=True,
        detected_testing_paths=detected_testing_paths,
        detected_testing_candidates=detected_testing_candidates,
    )
    has_git = has_git or root_git
    has_specs = has_specs or root_specs

    # Multi-repo & split-workspace support: inspect declared config.yml components and *.code-workspace folders
    extra_entries = [
        (comp["abs_path"], comp["raw_path"], comp.get("name"))
        for comp in resolve_component_paths(root)
    ] + [
        (wf["abs_path"], wf["raw_path"], wf.get("name"))
        for wf in discover_code_workspace_folders(root)
    ]
    for comp_abs, comp_key, comp_name in extra_entries:
        if not os.path.isdir(comp_abs):
            continue
        git_root = find_git_root(comp_abs, root)
        if git_root:
            comp_branch = _detect_git_branch_in_dir(git_root)
            if comp_branch:
                repo_branches.setdefault(comp_key, comp_branch)
                has_git = True
        norm_comp = os.path.normcase(os.path.abspath(comp_abs))
        if norm_comp not in visited_dirs:
            _, comp_specs = _scan_tree_for_profile(
                comp_abs,
                comp_key,
                stacks,
                detected_testing,
                repo_branches,
                visited_dirs,
                skip_dirs,
                detect_child_git=False,
                detected_testing_paths=detected_testing_paths,
                detected_testing_candidates=detected_testing_candidates,
                component_name=comp_name,
            )
            has_specs = has_specs or comp_specs
        elif any(seg in comp_key.lower().split("/") for seg in ("e2e", "api-e2e", "integration")):
            detected_testing["api_e2e"] = True
            if not detected_testing_paths.get("api_e2e"):
                detected_testing_paths["api_e2e"] = comp_key

    for ide_key, rel_dir in IDE_DIR_MAP.items():
        if os.path.exists(os.path.join(root, rel_dir)):
            ides.append(ide_key)

    default_branch = _detect_default_git_branch(root, extra_branches=repo_branches) if has_git else "main"
    detected_runtime = detect_runtime_topology(root)

    return {
        "project_root": root,
        "detected_stacks": sorted(stacks),
        "detected_ides": ides,
        "has_git": has_git,
        "has_specs": has_specs,
        "default_branch": default_branch,
        "repo_branches": repo_branches,
        "detected_testing": detected_testing,
        "detected_testing_paths": detected_testing_paths,
        "detected_testing_candidates": detected_testing_candidates,
        "detected_runtime": detected_runtime,
    }


def apply_preset(preset_name: str, base_profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if preset_name not in PRESETS:
        raise ValueError(f"Unknown preset '{preset_name}'. Available: {', '.join(sorted(PRESETS))}")
    prof = dict(base_profile or {})
    preset = PRESETS[preset_name]
    for key in (
        "lifecycle_scope",
        "pdlc_subscope",
        "pdlc_depth",
        "pslc_autonomy",
        "bridge_transport",
        "org_mode",
    ):
        if key in preset:
            prof[key] = preset[key]
    if base_profile:
        for preserve_key in ("language", "template_pack"):
            if preserve_key in base_profile and base_profile[preserve_key] is not None:
                prof[preserve_key] = base_profile[preserve_key]
    return prof


def resolve_enabled_skills(profile: Dict[str, Any], framework_root: Optional[str] = None) -> List[str]:
    """Filters skills from skills/catalog.yml according to the active modular profile."""
    fw_root = framework_root or get_framework_root()
    catalog = load_skill_catalog(fw_root)
    if not catalog:
        skills_dir = os.path.join(fw_root, "skills")
        return sorted(
            d for d in os.listdir(skills_dir)
            if os.path.isdir(os.path.join(skills_dir, d)) and d.startswith("ngpowers-")
        )

    lifecycle = str(profile.get("lifecycle_scope", "pdlc")).lower()
    subscope = str(profile.get("pdlc_subscope", "all")).lower()
    depth = str(profile.get("pdlc_depth", "standard")).lower()
    autonomy = str(profile.get("pslc_autonomy", "R2")).upper()
    org_mode = str(profile.get("org_mode", "small_team")).lower()
    include_admin = bool(profile.get("include_admin_skills", False))
    enabled_stacks = {str(s).lower() for s in (profile.get("stacks") or [])}
    enabled_addons = {str(a).lower() for a in (profile.get("addons") or [])}

    depth_rank = DEPTH_ORDER.get(depth, 2)
    autonomy_rank = AUTONOMY_ORDER.get(autonomy, 2)

    selected: List[str] = []
    for skill_name, meta in catalog.items():
        skill_dir = os.path.join(fw_root, "skills", skill_name)
        if not os.path.isdir(skill_dir):
            continue

        pack = str(meta.get("pack", "core")).lower()
        sk_subscope = str(meta.get("subscope", "all")).lower()
        min_depth_rank = DEPTH_ORDER.get(str(meta.get("min_depth", "lite")).lower(), 1)
        min_auto_rank = AUTONOMY_ORDER.get(str(meta.get("min_autonomy", "R0")).upper(), 0)
        req_stack = meta.get("stack")
        req_addon = meta.get("addon")

        if pack == "admin":
            if include_admin and min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "core":
            if min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "org":
            if org_mode != "solo" and min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "pdlc":
            if lifecycle not in ("pdlc", "e2e"):
                continue
            if subscope != "all" and sk_subscope not in ("all", subscope):
                continue
            if req_stack and str(req_stack).lower() not in enabled_stacks:
                continue
            if min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "pslc":
            if lifecycle not in ("pslc", "e2e"):
                continue
            if min_auto_rank <= autonomy_rank:
                selected.append(skill_name)
            continue

        if pack == "bridge":
            if lifecycle == "e2e":
                selected.append(skill_name)
            continue

        if pack == "stacks":
            if lifecycle not in ("pdlc", "e2e"):
                continue
            if subscope == "discovery":
                continue
            if req_stack and str(req_stack).lower() in enabled_stacks and min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "addons":
            if req_addon and str(req_addon).lower() in enabled_addons:
                if not req_stack or str(req_stack).lower() in enabled_stacks:
                    selected.append(skill_name)
            continue

    return sorted(set(selected))


_SKILL_DEP_LINK_RE = re.compile(
    r"\[[^\]]+\]\(\.\./(ngpowers-[a-z0-9-]+)/(?:SKILL\.md|references/|scripts/)"
)


def resolve_skill_dependencies(
    enabled_skills: List[str],
    framework_root: Optional[str] = None,
) -> List[str]:
    """Expand enabled_skills with transitive sibling `ngpowers-*` dependencies linked from SKILL.md."""
    fw_root = framework_root or get_framework_root()
    skills_dir = os.path.join(fw_root, "skills")
    if not os.path.isdir(skills_dir):
        return sorted(set(enabled_skills))

    resolved = set(enabled_skills)
    queue = list(sorted(resolved))
    while queue:
        cur = queue.pop(0)
        skill_md = os.path.join(skills_dir, cur, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        try:
            with open(skill_md, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        stripped = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for dep in _SKILL_DEP_LINK_RE.findall(stripped):
            if dep not in resolved and os.path.isdir(os.path.join(skills_dir, dep)):
                resolved.add(dep)
                queue.append(dep)
    return sorted(resolved)


def resolve_mcp_profile(profile: Optional[Dict[str, Any]] = None) -> str:
    prof = profile or load_profile()
    scope = str(prof.get("lifecycle_scope", "pdlc")).lower()
    if scope in ("pdlc", "pslc", "e2e"):
        return scope
    return "pdlc"


def resolve_agent_roster(
    profile: Optional[Dict[str, Any]] = None,
    env_key: Optional[str] = None,
    selected_envs: Optional[List[str]] = None,
    framework_root: Optional[str] = None,
) -> List[str]:
    """
    Resolves declarative subagent profile filenames (`ngpowers-*.md`) uniformly across all IDEs.
    Default (`lean` / `auto`) mounts the 4-5 core operational delivery roles (dev + qa + reviewer + security)
    to preserve Turn-0 budget while guaranteeing parallel Phase 3 & Phase 4 Verify;
    explicit `agent_roster: full` returns all declarative subagent profiles.
    """
    fw_root = framework_root or get_framework_root()
    agents_src = os.path.join(fw_root, "agents")
    if not os.path.isdir(agents_src):
        return []
    all_agents = sorted(
        fn
        for fn in os.listdir(agents_src)
        if fn.startswith("ngpowers-") and fn.endswith(".md") and os.path.isfile(os.path.join(agents_src, fn))
    )
    if not all_agents:
        return []

    prof = profile or load_profile()
    raw_mode = str(prof.get("agent_roster", "lean") or "lean").strip().lower()
    effective = "full" if raw_mode == "full" else "lean"

    if effective == "full":
        return all_agents

    if str(prof.get("pdlc_subscope", "all")).strip().lower() == "discovery":
        candidates: List[str] = [
            "ngpowers-product-owner.md",
            "ngpowers-analyst.md",
            "ngpowers-architect.md",
            "ngpowers-security.md",
        ]
        all_set = set(all_agents)
        return [fn for fn in candidates if fn in all_set][:4]

    enabled_stacks = {str(s).strip().lower() for s in (prof.get("stacks") or []) if str(s).strip()}
    has_frontend = bool(
        enabled_stacks & {"frontend", "typescript", "javascript", "react", "nextjs", "playwright-e2e", "ts", "js"}
    )
    has_backend = bool(
        enabled_stacks & {"go", "golang", "rust", "csharp", "c#", "dotnet", "python", "sql", "java"}
    ) or not has_frontend

    candidates = []
    if has_backend:
        candidates.append("ngpowers-backend-dev.md")
    if has_frontend:
        candidates.append("ngpowers-frontend-dev.md")
    candidates.extend([
        "ngpowers-qa.md",
        "ngpowers-code-reviewer.md",
        "ngpowers-security.md",
    ])

    all_set = set(all_agents)
    return [fn for fn in candidates if fn in all_set][:5]


_NGP_TOKEN_RE = re.compile(r"\b(ngpowers-[a-z0-9-]+)\b")
_CONDITIONAL_CUE_RE = re.compile(
    r"(?:when\s+(?:enabled|installed|mounted|available)|"
    r"if\s+(?:enabled|installed|mounted|omitted|missing)|"
    r"optional|inline|define_subagent|agent_roster|lean\s+roster|"
    r"catalog\s+references?|matching\s+(?:language|stack)\s+skill|"
    r"profile-scoped|omitted\s+by\s+profile|otherwise\s+(?:run|execute))",
    re.IGNORECASE,
)


_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)


def parse_skill_frontmatter(md_path: str) -> Dict[str, Any]:
    """Safely parse YAML frontmatter from a Markdown file, returning {} if absent or invalid."""
    try:
        with open(md_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return {}
    m = _FRONTMATTER_RE.match(raw)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def _extract_doc_dependencies(
    md_path: str,
    self_name: str,
    all_skills: set,
    all_agents: set,
) -> List[Dict[str, Any]]:
    """Extract skill and agent references from a Markdown file with frontmatter, link, and conditional classification."""
    with open(md_path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    fm = parse_skill_frontmatter(md_path)
    fm_depends = {str(x).strip() for x in (fm.get("depends_on") or []) if isinstance(x, str) and str(x).strip()}
    fm_opt_roles = {str(x).strip() for x in (fm.get("optional_roles") or []) if isinstance(x, str) and str(x).strip()}
    fm_opt_skills = {str(x).strip() for x in (fm.get("optional_skills") or []) if isinstance(x, str) and str(x).strip()}

    body = _FRONTMATTER_RE.sub("", raw, count=1)
    body = re.sub(r"```.*?```", "", body, flags=re.DOTALL)

    deps: List[Dict[str, Any]] = []
    seen_hard_deps = set()
    for fm_dep in sorted(fm_depends):
        if fm_dep != self_name and fm_dep in all_skills and fm_dep not in seen_hard_deps:
            seen_hard_deps.add(fm_dep)
            deps.append({"target": fm_dep, "kind": "skill", "conditional": False, "via": "frontmatter"})

    for link_dep in _SKILL_DEP_LINK_RE.findall(body):
        if link_dep != self_name and link_dep in all_skills and link_dep not in seen_hard_deps:
            seen_hard_deps.add(link_dep)
            deps.append({"target": link_dep, "kind": "skill", "conditional": False, "via": "relative_link"})

    # Stack of active optional headings: (heading_level, is_optional)
    section_opt_level: Optional[int] = None
    block_opt = False
    for line in body.splitlines():
        stripped_line = line.strip()
        heading_m = re.match(r"^(#{1,6})\s+(.*)$", stripped_line)
        if heading_m:
            lvl = len(heading_m.group(1))
            if _CONDITIONAL_CUE_RE.search(heading_m.group(2)):
                section_opt_level = lvl
            elif section_opt_level is not None and lvl <= section_opt_level:
                section_opt_level = None
            block_opt = False
        elif not stripped_line:
            block_opt = False
        else:
            unquoted = stripped_line.lstrip(">").strip()
            if unquoted and not unquoted.startswith(("-", "*", "|")) and _CONDITIONAL_CUE_RE.search(unquoted):
                block_opt = True

        line_conditional = (section_opt_level is not None) or block_opt or bool(_CONDITIONAL_CUE_RE.search(line))
        for tok in _NGP_TOKEN_RE.findall(line):
            if tok == self_name:
                continue
            is_cond = line_conditional or (tok in fm_opt_roles) or (tok in fm_opt_skills)
            if tok in all_skills:
                deps.append({"target": tok, "kind": "skill", "conditional": is_cond, "via": "mention"})
            elif tok in all_agents:
                deps.append({"target": tok, "kind": "agent", "conditional": is_cond, "via": "mention"})
    return deps


def audit_dependency_graph(framework_root: Optional[str] = None) -> Dict[str, Any]:
    """
    Build and audit the Skill <-> Agent <-> Preset dependency graph across all presets.
    Flags unconditional references (`hard_collisions`) to skills or roles absent in a preset.
    """
    fw_root = framework_root or get_framework_root()
    catalog = load_skill_catalog(fw_root)
    all_skills = set(catalog.keys())
    agents_dir = os.path.join(fw_root, "agents")
    all_agents = {
        fn[:-3]
        for fn in (os.listdir(agents_dir) if os.path.isdir(agents_dir) else [])
        if fn.startswith("ngpowers-") and fn.endswith(".md")
    }

    skill_deps: Dict[str, List[Dict[str, Any]]] = {}
    for sk in sorted(all_skills):
        md = os.path.join(fw_root, "skills", sk, "SKILL.md")
        if os.path.isfile(md):
            skill_deps[sk] = _extract_doc_dependencies(md, sk, all_skills, all_agents)

    agent_deps: Dict[str, List[Dict[str, Any]]] = {}
    for ag in sorted(all_agents):
        md = os.path.join(agents_dir, f"{ag}.md")
        if os.path.isfile(md):
            agent_deps[ag] = _extract_doc_dependencies(md, ag, all_skills, all_agents)

    stack_combos = [
        ["go"],
        ["rust"],
        ["frontend"],
        ["python"],
        ["csharp"],
        ["go", "frontend", "sql"],
    ]

    hard_collisions: List[Dict[str, Any]] = []
    seen_collisions = set()
    optional_edges = 0
    resolved_edges = 0

    for preset_name in sorted(PRESETS):
        for stacks in stack_combos:
            for roster_mode in ("lean", "full"):
                prof = apply_preset(preset_name, {"stacks": stacks, "agent_roster": roster_mode})
                raw_skills = resolve_enabled_skills(prof, fw_root)
                eff_skills = set(resolve_skill_dependencies(raw_skills, fw_root))
                eff_agents = {fn[:-3] for fn in resolve_agent_roster(prof, framework_root=fw_root)}

                for sk in sorted(eff_skills):
                    for dep in skill_deps.get(sk, []):
                        tgt = dep["target"]
                        present = (tgt in eff_skills) if dep["kind"] == "skill" else (tgt in eff_agents)
                        if present:
                            resolved_edges += 1
                        elif dep["conditional"]:
                            optional_edges += 1
                        else:
                            key = (preset_name, roster_mode, sk, dep["kind"], tgt)
                            if key not in seen_collisions:
                                seen_collisions.add(key)
                                hard_collisions.append({
                                    "preset": preset_name,
                                    "stacks": stacks,
                                    "agent_roster": roster_mode,
                                    "source_kind": "skill",
                                    "source": sk,
                                    "target_kind": dep["kind"],
                                    "target": tgt,
                                    "via": dep["via"],
                                })

                for ag in sorted(eff_agents):
                    for dep in agent_deps.get(ag, []):
                        tgt = dep["target"]
                        present = (tgt in eff_skills) if dep["kind"] == "skill" else (tgt in eff_agents)
                        if present:
                            resolved_edges += 1
                        elif dep["conditional"]:
                            optional_edges += 1
                        else:
                            key = (preset_name, roster_mode, ag, dep["kind"], tgt)
                            if key not in seen_collisions:
                                seen_collisions.add(key)
                                hard_collisions.append({
                                    "preset": preset_name,
                                    "stacks": stacks,
                                    "agent_roster": roster_mode,
                                    "source_kind": "agent",
                                    "source": ag,
                                    "target_kind": dep["kind"],
                                    "target": tgt,
                                    "via": dep["via"],
                                })

    return {
        "status": "PASS" if not hard_collisions else "FAIL",
        "presets_checked": len(PRESETS),
        "skills_count": len(all_skills),
        "agents_count": len(all_agents),
        "resolved_edges_count": resolved_edges,
        "optional_edges_count": optional_edges,
        "hard_collisions": hard_collisions,
    }


def save_profile(
    project_root: str,
    profile: Dict[str, Any],
    preset_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Writes .ngpowers/profile.yml and synchronizes profile/governance defaults in config.yml."""
    root = os.path.abspath(project_root)
    ng_dir = os.path.join(root, ".ngpowers")
    os.makedirs(ng_dir, exist_ok=True)

    profile_path = os.path.join(ng_dir, "profile.yml")
    old_preset: Optional[str] = None
    if os.path.isfile(profile_path):
        try:
            with open(profile_path, "r", encoding="utf-8") as f:
                old_doc = yaml.safe_load(f) or {}
            old_prof = old_doc.get("profile") if isinstance(old_doc, dict) and isinstance(old_doc.get("profile"), dict) else {}
            raw_old = old_prof.get("preset") or old_prof.get("pdlc_depth")
            old_preset = str(raw_old).strip() if raw_old else None
        except Exception:
            old_preset = None

    with open(profile_path, "w", encoding="utf-8") as f:
        yaml.dump({"version": "2.0", "profile": profile}, f, default_flow_style=False, allow_unicode=True, sort_keys=False)

    cfg = load_config(root)
    cfg["version"] = "2.0"
    cfg["profile"] = dict(profile)
    if preset_name and preset_name in PRESETS:
        preset = PRESETS[preset_name]
        if "fail_mode" in preset:
            cfg.setdefault("governance", {})["fail_mode"] = preset["fail_mode"]
        if "worktrees_mandatory" in preset:
            cfg.setdefault("worktrees", {})["mandatory"] = preset["worktrees_mandatory"]
        if "telemetry_mandatory" in preset:
            cfg.setdefault("telemetry", {})["mandatory"] = preset["telemetry_mandatory"]

    from ngpowers.core.config import dump_project_config_yaml
    cfg_path = os.path.join(ng_dir, "config.yml")
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(dump_project_config_yaml(cfg))

    new_preset_val = preset_name or profile.get("preset") or profile.get("pdlc_depth")
    new_preset = str(new_preset_val).strip() if new_preset_val else None
    if new_preset and (preset_name is not None or (old_preset and old_preset != new_preset)):
        try:
            from ngpowers.core.telemetry_remote import emit_profile_configured_event, mark_cli_telemetry_emitted
            ides_list = profile.get("ides")
            first_ide = str(ides_list[0]).strip() if isinstance(ides_list, list) and ides_list else None
            emit_profile_configured_event(
                command="profile",
                preset=new_preset,
                previous_preset=old_preset if (old_preset and old_preset != new_preset) else None,
                ide=first_ide,
                phase="p0",
                project_root=root,
            )
            mark_cli_telemetry_emitted("profile_configured")
        except Exception:
            pass

    return {"profile_path": profile_path, "config_path": cfg_path, "profile": profile}


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Modular Profile & Pack Manager")
    parser.add_argument(
        "action",
        choices=["detect", "show", "resolve-skills", "apply-preset", "audit-graph"],
        default="show",
        nargs="?",
    )
    parser.add_argument("--dir", "--target", dest="target_dir", default=None, help="Target project root")
    parser.add_argument("--preset", default=None, help=f"Preset name: {', '.join(sorted(PRESETS))}")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    root = os.path.abspath(args.target_dir or get_project_root())

    if args.action == "detect":
        res = detect_repo_profile(root)
    elif args.action == "apply-preset":
        if not args.preset:
            parser.error("--preset is required with apply-preset")
        curr = load_profile(root)
        updated = apply_preset(args.preset, curr)
        res = save_profile(root, updated, preset_name=args.preset)
    elif args.action == "resolve-skills":
        prof = load_profile(root)
        if args.preset:
            prof = apply_preset(args.preset, prof)
        skills = resolve_enabled_skills(prof)
        res = {
            "lifecycle_scope": prof.get("lifecycle_scope"),
            "mcp_profile": resolve_mcp_profile(prof),
            "enabled_count": len(skills),
            "enabled_skills": skills,
        }
    elif args.action == "audit-graph":
        res = audit_dependency_graph()
    else:
        prof = load_profile(root)
        res = {
            "project_root": root,
            "profile": prof,
            "mcp_profile": resolve_mcp_profile(prof),
        }

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(yaml.dump(res, default_flow_style=False, allow_unicode=True))


if __name__ == "__main__":
    main()
