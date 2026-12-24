#!/usr/bin/env python3
"""
pslc_onboard.py - AI-PSLC Day 0 Operational Onboarding, Completeness Doctor & Knowledge Seeder.
Bridges the gap between empty post-init PSLC scaffolding and operational Day 1 / Day 2 readiness:
- Detects runtime orchestrator (kubernetes | docker_compose | docker_swarm | systemd | release_artifact | local_dev)
- Populates safe read-only pslc.context_connectors.local_commands without overwriting user keys
- Generates runtime-specific custom APPROVED runbooks and Git-as-Code service passports
- Deterministically seeds .ngpowers/knowledge/seed.yml + state.db Knowledge Mesh
- Audits PSLC completeness (`ngpowers pslc doctor`) and detects unintegrated deploy/CI scripts
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional
import yaml

from ngpowers.ops.knowledge_mesh import DEFAULT_REVIEW_SLA_DAYS, list_stale_nodes, sync_seed_file
from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_components,
    get_framework_root,
    get_project_root,
    get_pslc_config,
    load_config,
    load_profile,
    resolve_config_path,
    validate_safe_identifier,
)
from ngpowers.ops.ops_triage import validate_readonly_command
from ngpowers.cli.profile_manager import detect_runtime_topology
from ngpowers.ops.runbook_engine import _find_runbook_file, execute_runbook
from ngpowers.ops.service_lifecycle import evaluate_orr, sync_all_service_passports, validate_doc_ref
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

RUNTIME_MODES = (
    "kubernetes",
    "docker_compose",
    "docker_swarm",
    "systemd",
    "release_artifact",
    "local_dev",
)

CLUSTER_OR_SERVER_MODES = frozenset({"kubernetes", "docker_compose", "docker_swarm", "systemd"})

_MARKER_BLOCK_RE = re.compile(
    r"<!-- NGPowers Rules Start -->[\s\S]*?<!-- NGPowers Rules End -->",
    re.MULTILINE,
)

_RUNTIME_TEMPLATE_FILES: Dict[str, List[tuple]] = {
    "kubernetes": [
        ("kubernetes/k8s_service_restart.yml", "{service}-restart.yml"),
        ("kubernetes/k8s_release_rollback.yml", "{service}-rollback.yml"),
        ("kubernetes/k8s_post_deploy_verify.yml", "{service}-verify.yml"),
    ],
    "docker_compose": [
        ("docker_compose/compose_service_restart.yml", "{service}-restart.yml"),
        ("docker_compose/compose_release_rollback.yml", "{service}-rollback.yml"),
        ("docker_compose/compose_post_deploy_verify.yml", "{service}-verify.yml"),
    ],
    "docker_swarm": [
        ("docker_swarm/swarm_service_restart.yml", "{service}-restart.yml"),
        ("docker_swarm/swarm_release_rollback.yml", "{service}-rollback.yml"),
    ],
    "systemd": [
        ("systemd/systemd_service_restart.yml", "{service}-restart.yml"),
        ("systemd/systemd_release_rollback.yml", "{service}-rollback.yml"),
    ],
    "release_artifact": [
        ("release_artifact/artifact_release_verify.yml", "{service}-verify.yml"),
        ("release_artifact/artifact_release_rollback.yml", "{service}-rollback.yml"),
    ],
    "local_dev": [
        ("release_artifact/artifact_release_verify.yml", "{service}-verify.yml"),
        ("release_artifact/artifact_release_rollback.yml", "{service}-rollback.yml"),
    ],
}


def _safe_slug(name: str, fallback: str = "app-service") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "").strip()).strip("-._").lower()
    if not cleaned:
        return fallback
    try:
        return validate_safe_identifier(cleaned, "service_id")
    except ValueError:
        return fallback


def build_default_local_commands(
    runtime_mode: str,
    namespace: str = "",
    stack: str = "",
    compose_file: str = "",
    has_logs_dir: bool = False,
) -> Dict[str, str]:
    """Returns safe read-only pslc.context_connectors.local_commands adapted to the detected runtime."""
    mode = (runtime_mode or "").strip().lower()
    if mode == "kubernetes":
        ns = namespace.strip() or "default"
        return {
            "k8s_logs": f"kubectl logs deployment/{{service}} -n {ns} --tail=200",
            "k8s_events": f"kubectl get events -n {ns} --sort-by=.lastTimestamp",
            "k8s_pods": f"kubectl get pods -n {ns} -o wide",
            "k8s_describe": f"kubectl describe deployment/{{service}} -n {ns}",
        }
    if mode == "docker_compose":
        cf_flag = f"-f {compose_file.strip()} " if compose_file.strip() else ""
        return {
            "compose_logs": f"docker compose {cf_flag}logs --tail=200 {{service}}".replace("  ", " "),
            "compose_ps": f"docker compose {cf_flag}ps".replace("  ", " "),
            "compose_events": f"docker compose {cf_flag}events --since 15m".replace("  ", " "),
        }
    if mode == "docker_swarm":
        prefix = f"{stack.strip()}_" if stack.strip() else ""
        cmds = {
            "swarm_logs": f"docker service logs --tail=200 {prefix}{{service}}",
            "swarm_ps": f"docker service ps --no-trunc {prefix}{{service}}",
            "swarm_inspect": f"docker service inspect {prefix}{{service}}",
        }
        if stack.strip():
            cmds["stack_services"] = f"docker stack services {stack.strip()}"
        return cmds
    if mode == "systemd":
        return {
            "systemd_status": "systemctl status {service} --no-pager",
            "journal_logs": "journalctl -u {service} -n 200 --no-pager",
        }
    # release_artifact / local_dev / local_only
    cmds = {
        "git_recent": "git log -n 20 --oneline",
    }
    if has_logs_dir:
        cmds["app_logs"] = "tail -n 200 logs/{service}.log"
    return cmds


def _suggest_ci_template(rel_path: str) -> str:
    low = rel_path.lower()
    if low.endswith(".ps1"):
        return "templates/ci/deploy-pslc-gate.ps1"
    if low.endswith(".sh"):
        return "templates/ci/deploy-pslc-gate.sh"
    if ".github/workflows/" in low:
        return "templates/ci/github-actions-pslc.yml"
    if ".gitea/workflows/" in low or ".gitverse/workflows/" in low:
        return "templates/ci/gitea-gitverse-release.yml"
    if low.endswith(".gitlab-ci.yml"):
        return "templates/ci/gitlab-ci-pslc.yml"
    if os.path.basename(low).startswith("jenkinsfile") or low.endswith(".jenkinsfile"):
        return "templates/ci/jenkins-release-verdict.Jenkinsfile"
    if os.path.basename(low) == "bitbucket-pipelines.yml":
        return "templates/ci/bitbucket-pipelines-release.yml"
    if ".sourcecraft/" in low or "azure-pipelines" in low:
        return "templates/ci/custom-cli-sourcecraft-azure.yml"
    if os.path.basename(low) in ("makefile", "taskfile.yml", "taskfile.yaml", "justfile"):
        return "templates/ci/makefile-pslc-gate.mk"
    return "templates/ci/deploy-pslc-gate.sh"


def check_pslc_completeness(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Deterministic AI-PSLC completeness audit (`ngpowers pslc doctor`).
    Detects hollow post-init PSLC state: empty local_commands, invalid connectors, empty/stale
    Knowledge Mesh, missing service passports, high-tier services stuck on base-* stub runbooks,
    missing rollback docs, and unintegrated deploy/CI scripts.
    """
    root = os.path.abspath(project_root or get_project_root())
    prof = load_profile(root)
    scope = str(prof.get("lifecycle_scope", "pdlc")).strip().lower()
    if scope not in ("pslc", "e2e"):
        return {
            "status": "skipped_pdlc_only",
            "lifecycle_scope": scope,
            "healthy": True,
            "gaps": [],
            "metrics": {},
        }

    cfg = load_config(root)
    pslc_cfg = cfg.get("pslc") or {}
    runtime_cfg = pslc_cfg.get("runtime") if isinstance(pslc_cfg.get("runtime"), dict) else {}
    connectors = pslc_cfg.get("context_connectors") if isinstance(pslc_cfg.get("context_connectors"), dict) else {}
    local_cmds = connectors.get("local_commands") if isinstance(connectors.get("local_commands"), dict) else {}
    allowed_log_dirs = connectors.get("allowed_log_dirs") if isinstance(connectors.get("allowed_log_dirs"), list) else []
    has_external_mcp = any(
        k.endswith("_mcp") and isinstance(v, str) and v.strip() and v.strip() != "local_otel"
        for k, v in connectors.items()
    )

    detected_runtime = detect_runtime_topology(root)
    runtime_mode = str(runtime_cfg.get("mode") or "").strip().lower()
    effective_mode = runtime_mode or detected_runtime["primary_mode"]

    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    svc_rows = db.run_query(
        "SELECT service_id, tier, runbook_refs_json, rollback_plan_ref, orr_status "
        "FROM service_catalog WHERE lifecycle_stage != 'decommissioned' ORDER BY service_id;",
        fetch_all=True,
    ) or []
    dep_cnt_row = db.run_query("SELECT COUNT(*) FROM deployments;", fetch_all=False)
    cp_cnt_row = db.run_query("SELECT COUNT(*) FROM change_passports;", fetch_all=False)
    tasks_cnt_row = db.run_query("SELECT COUNT(*) FROM tasks;", fetch_all=False)
    inc_cnt_row = db.run_query("SELECT COUNT(*) FROM incidents;", fetch_all=False)
    ca_cnt_row = db.run_query("SELECT COUNT(*) FROM change_assessments;", fetch_all=False)
    dep_cnt = int(dep_cnt_row[0]) if dep_cnt_row else 0
    cp_cnt = int(cp_cnt_row[0]) if cp_cnt_row else 0
    tasks_cnt = int(tasks_cnt_row[0]) if tasks_cnt_row else 0
    inc_cnt = int(inc_cnt_row[0]) if inc_cnt_row else 0
    ca_cnt = int(ca_cnt_row[0]) if ca_cnt_row else 0

    km_stale = list_stale_nodes(project_root=root, db_path=resolved_db)
    km_active = int(km_stale.get("total_active", 0))
    km_freshness = float(km_stale.get("freshness_pct", 100.0))

    gaps: List[Dict[str, Any]] = []

    if not runtime_mode:
        gaps.append({
            "code": "PSLC_RUNTIME_UNSET",
            "severity": "WARNING",
            "message": f"pslc.runtime.mode is unset in .ngpowers/config.yml (auto-detected: '{detected_runtime['primary_mode']}').",
            "recommended_fix": "ngpowers pslc onboard --apply",
        })

    if not svc_rows:
        gaps.append({
            "code": "PSLC_NO_SERVICES_REGISTERED",
            "severity": "WARNING",
            "message": "No active services registered in service_catalog (.ngpowers/services/*.yml).",
            "recommended_fix": "ngpowers pslc onboard --apply",
        })

    if not local_cmds and not has_external_mcp:
        gaps.append({
            "code": "PSLC_EMPTY_LOCAL_CONNECTORS",
            "severity": "WARNING",
            "message": "pslc.context_connectors.local_commands is empty and no external logs/metrics MCP is configured.",
            "recommended_fix": "ngpowers pslc onboard --apply",
        })
    else:
        for cname, c_tpl in sorted(local_cmds.items()):
            sample_cmd = (
                str(c_tpl)
                .replace("{service}", "sample-service")
                .replace("{namespace}", str(runtime_cfg.get("namespace") or "default"))
                .replace("{stack}", str(runtime_cfg.get("stack") or "app"))
                .replace("{unit}", "sample-service")
                .replace("{compose_file}", str(runtime_cfg.get("compose_file") or "docker-compose.yml"))
            )
            ok, _, err = validate_readonly_command(sample_cmd, project_root=root, allowed_log_dirs=allowed_log_dirs)
            if not ok:
                gaps.append({
                    "code": "PSLC_INVALID_CONNECTOR",
                    "severity": "ERROR",
                    "message": f"Connector '{cname}' will be blocked by ops_triage read-only guard: {err}",
                    "recommended_fix": f"Fix or replace pslc.context_connectors.local_commands.{cname} in .ngpowers/config.yml",
                })

    if km_active == 0:
        gaps.append({
            "code": "PSLC_EMPTY_KNOWLEDGE_MESH",
            "severity": "WARNING",
            "message": "Knowledge Mesh has 0 active nodes (ops-triage and runbooks lack project caveats & known errors).",
            "recommended_fix": "ngpowers pslc seed-knowledge --json",
        })
    elif km_freshness < 90.0:
        gaps.append({
            "code": "PSLC_STALE_KNOWLEDGE_MESH",
            "severity": "INFO",
            "message": f"Knowledge Mesh freshness is {km_freshness}% (< 90%, stale={km_stale.get('stale_count', 0)}).",
            "recommended_fix": "ngpowers knowledge stale --json",
        })

    stub_services: List[str] = []
    missing_rb_files: List[str] = []
    unpassed_orr: List[str] = []

    for sid, tier, rbs_raw, rb_ref, orr_st in svc_rows:
        if str(orr_st or "pending").lower() != "passed":
            unpassed_orr.append(sid)
        ref_str = (rb_ref or "").strip()
        if not ref_str:
            missing_rb_files.append(f"{sid}:<empty>")
        else:
            rb_ok, _rb_err = validate_doc_ref(ref_str, root, "rollback_plan_ref", require_file_exists=True)
            if not rb_ok:
                missing_rb_files.append(f"{sid}:{ref_str}")

        if tier in ("tier0_critical", "tier1_high") and effective_mode in CLUSTER_OR_SERVER_MODES:
            try:
                refs = json.loads(rbs_raw or "[]")
            except Exception:
                refs = []
            has_custom = False
            for r_id in refs:
                r_path = _find_runbook_file(r_id, root)
                if r_path:
                    try:
                        with open(r_path, "r", encoding="utf-8") as rf:
                            rdoc = yaml.safe_load(rf) or {}
                        if str(rdoc.get("tier", "base")).lower() != "base":
                            has_custom = True
                            break
                    except Exception:
                        pass
            if not has_custom:
                stub_services.append(sid)

    if stub_services:
        gaps.append({
            "code": "PSLC_STUB_RUNBOOKS_FOR_HIGH_TIER",
            "severity": "WARNING",
            "message": f"High-tier service(s) rely only on abstract base-* stub runbooks: {', '.join(stub_services)}.",
            "recommended_fix": "ngpowers pslc onboard --apply",
        })

    if missing_rb_files:
        gaps.append({
            "code": "PSLC_MISSING_ROLLBACK_FILE",
            "severity": "WARNING",
            "message": f"Missing rollback_plan_ref file(s): {', '.join(missing_rb_files)}.",
            "recommended_fix": "Create rollback doc or run 'ngpowers pslc onboard --apply'",
        })

    unintegrated = detected_runtime.get("unintegrated_deploy_files") or []
    if unintegrated and dep_cnt == 0 and cp_cnt == 0:
        gaps.append({
            "code": "PSLC_DEPLOY_HOOK_MISSING",
            "severity": "WARNING",
            "message": (
                f"Deploy/CI file(s) lack Day 1 PSLC hooks ({', '.join(unintegrated[:4])}) "
                "and deployments/change_passports tables are empty."
            ),
            "recommended_fix": (
                f"Integrate opt-in 'ngpowers change pre-deploy' & 'post-deploy' using "
                f"{_suggest_ci_template(unintegrated[0])}"
            ),
        })

    deploy_target = str(runtime_cfg.get("deploy_target") or "").strip().lower()
    ci_cfg = pslc_cfg.get("ci") if isinstance(pslc_cfg.get("ci"), dict) else {}
    from ngpowers.ops.release_providers.base import validate_ci_config
    ci_val = validate_ci_config(ci_cfg)
    if not ci_val["valid"]:
        gaps.append({
            "code": "PSLC_CI_CONFIG_INVALID",
            "severity": "WARNING",
            "message": f"Invalid pslc.ci configuration: {'; '.join(ci_val['errors'][:3])}",
            "recommended_fix": "Fix pslc.ci errors and verify with 'ngpowers release doctor --json'",
        })
    elif deploy_target == "ci" and not ci_val.get("provider"):
        gaps.append({
            "code": "PSLC_CI_PROVIDER_UNSET",
            "severity": "INFO",
            "message": "pslc.runtime.deploy_target='ci' is set, but pslc.ci.provider is empty.",
            "recommended_fix": "Configure pslc.ci.provider in .ngpowers/config.yml and run 'ngpowers release doctor --json'",
        })

    dormant_pslc = bool(
        scope == "e2e"
        and tasks_cnt >= 5
        and dep_cnt == 0
        and inc_cnt == 0
        and ca_cnt == 0
    )
    if dormant_pslc:
        gaps.append({
            "code": "PSLC_DORMANT_IN_E2E",
            "severity": "INFO",
            "message": (
                f"lifecycle_scope='e2e' with {tasks_cnt} PDLC tasks, but 0 deployments, incidents, "
                "or change assessments recorded."
            ),
            "recommended_fix": (
                "Switch to 'ngpowers profile apply-preset --preset pdlc-standard' to save Turn-0 tokens, "
                "or record releases via 'ngpowers bridge record-deploy --service <id>'"
            ),
        })

    healthy = len(gaps) == 0
    return {
        "status": "healthy" if healthy else "incomplete",
        "healthy": healthy,
        "lifecycle_scope": scope,
        "dormant_pslc": dormant_pslc,
        "org_mode": prof.get("org_mode", "small_team"),
        "runtime_mode": runtime_mode or "unset",
        "detected_runtime_mode": detected_runtime["primary_mode"],
        "recommend_pdlc_only": detected_runtime["recommend_pdlc_only"],
        "gaps_count": len(gaps),
        "gaps": gaps,
        "unpassed_orr_services": unpassed_orr,
        "metrics": {
            "services_count": len(svc_rows),
            "local_connectors_count": len(local_cmds),
            "knowledge_active_count": km_active,
            "knowledge_freshness_pct": km_freshness,
            "deployments_count": dep_cnt,
            "change_passports_count": cp_cnt,
            "tasks_count": tasks_cnt,
            "incidents_count": inc_cnt,
            "ci_provider": str(ci_val.get("provider") or ""),
            "ci_config_valid": bool(ci_val.get("valid", True)),
            "change_assessments_count": ca_cnt,
            "unintegrated_deploy_files_count": len(unintegrated),
        },
        "unintegrated_deploy_files": [
            {"file": f, "template": _suggest_ci_template(f)} for f in unintegrated
        ],
    }


def _extract_custom_doc_summary(abs_path: str) -> str:
    """Reads non-framework user content from a Markdown file, stripping managed NGPowers marker blocks."""
    try:
        with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read(16384)
    except OSError:
        return ""
    clean = _MARKER_BLOCK_RE.sub("", raw).strip()
    if len(clean) < 40:
        return ""
    headings = [ln.lstrip("# ").strip() for ln in clean.splitlines() if ln.strip().startswith(("# ", "## ", "### "))]
    if headings:
        return "Key sections: " + "; ".join(headings[:6])
    first_para = " ".join(ln.strip() for ln in clean.splitlines()[:4] if ln.strip())
    return first_para[:220]


def seed_deterministic_knowledge(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Deterministically extracts high-signal operational Knowledge Mesh nodes into
    .ngpowers/knowledge/seed.yml (preserving user-curated entries) and syncs them into state.db.
    """
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    seed_path = os.path.join(root, ".ngpowers", "knowledge", "seed.yml")

    existing_nodes: Dict[str, Dict[str, Any]] = {}
    if os.path.isfile(seed_path):
        try:
            with open(seed_path, "r", encoding="utf-8") as f:
                raw_seed = yaml.safe_load(f) or {}
            for item in (raw_seed.get("nodes") or []) if isinstance(raw_seed, dict) else []:
                if isinstance(item, dict) and item.get("node_id"):
                    existing_nodes[str(item["node_id"])] = item
        except Exception:
            pass

    discovered: List[Dict[str, Any]] = []

    def _stable_id(prefix: str, key: str) -> str:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:8].upper()
        return f"KM-SEED-{prefix}-{digest}"

    # 1. Custom runbooks (.ngpowers/runbooks/custom/*.yml)
    custom_rb_dir = os.path.join(root, ".ngpowers", "runbooks", "custom")
    if os.path.isdir(custom_rb_dir):
        for fn in sorted(os.listdir(custom_rb_dir)):
            if not fn.endswith((".yml", ".yaml")):
                continue
            full = os.path.join(custom_rb_dir, fn)
            try:
                with open(full, "r", encoding="utf-8") as f:
                    rdoc = yaml.safe_load(f) or {}
            except Exception:
                continue
            rb_id = str(rdoc.get("runbook_id") or os.path.splitext(fn)[0])
            svc = str(rdoc.get("service") or "")
            desc = str(rdoc.get("description") or f"Custom operational runbook {rb_id}")
            tags = sorted({str(t).lower() for t in (rdoc.get("tags") or [])} | {"runbook", rb_id.lower()})
            discovered.append({
                "node_id": _stable_id("RB", rb_id),
                "node_type": "runbook",
                "service_id": "" if svc == "generic-service" else svc,
                "title": f"Runbook: {rb_id}",
                "summary": desc,
                "file_path": f".ngpowers/runbooks/custom/{fn}",
                "tags": tags,
                "review_sla_days": DEFAULT_REVIEW_SLA_DAYS,
            })

    # 2. Service passports (.ngpowers/services/*.yml) -> protected processes & DR invariants
    svc_dir = os.path.join(root, ".ngpowers", "services")
    if os.path.isdir(svc_dir):
        for fn in sorted(os.listdir(svc_dir)):
            if not fn.endswith((".yml", ".yaml")):
                continue
            full = os.path.join(svc_dir, fn)
            try:
                with open(full, "r", encoding="utf-8") as f:
                    sdoc = yaml.safe_load(f) or {}
            except Exception:
                continue
            sid = str(sdoc.get("service_id") or os.path.splitext(fn)[0])
            prot = list(sdoc.get("protected_processes") or [])
            ups = list((sdoc.get("dependencies") or {}).get("upstream") or [])
            rb_ref = str(sdoc.get("rollback_plan_ref") or "")
            summary_parts = [f"Tier={sdoc.get('tier', 'tier2_standard')}"]
            if prot:
                summary_parts.append(f"Protected stateful resources (never auto-restart): {', '.join(prot)}")
            if ups:
                summary_parts.append(f"Upstream dependencies: {', '.join(ups)}")
            if rb_ref:
                summary_parts.append(f"Rollback ref: {rb_ref}")
            discovered.append({
                "node_id": _stable_id("SVC", sid),
                "node_type": "architecture",
                "service_id": sid,
                "title": f"Operational Contract & Protected Resources: {sid}",
                "summary": " | ".join(summary_parts),
                "file_path": f".ngpowers/services/{fn}",
                "tags": sorted({"passport", "protected", "architecture", sid.lower()} | {p.lower() for p in prot[:5]}),
                "review_sla_days": DEFAULT_REVIEW_SLA_DAYS,
            })

    # 3. Custom policies (.ngpowers/policies/*.yml)
    pol_dir = os.path.join(root, ".ngpowers", "policies")
    if os.path.isdir(pol_dir):
        for fn in sorted(os.listdir(pol_dir)):
            if not fn.endswith((".yml", ".yaml")):
                continue
            full = os.path.join(pol_dir, fn)
            try:
                with open(full, "r", encoding="utf-8") as f:
                    pdoc = yaml.safe_load(f) or {}
            except Exception:
                continue
            pols = pdoc.get("policies") if isinstance(pdoc, dict) else []
            titles = [str(p.get("title") or p.get("policy_id")) for p in (pols or []) if isinstance(p, dict)]
            discovered.append({
                "node_id": _stable_id("POL", fn),
                "node_type": "ops_guide",
                "service_id": "",
                "title": f"Governance Policies: {fn}",
                "summary": "; ".join(titles[:5]) or f"Custom operational policies from {fn}",
                "file_path": f".ngpowers/policies/{fn}",
                "tags": ["policy", "governance", "ops"],
                "review_sla_days": DEFAULT_REVIEW_SLA_DAYS,
            })

    # 4. Existing project operational docs & non-framework instructions (capped to avoid noise)
    doc_candidates: List[tuple] = []
    for rel_doc, label, ntype, tags in (
        ("AGENTS.md", "Project Agent Operational Guidelines (AGENTS.md)", "ops_guide", ["agents", "guidelines", "invariants"]),
        ("DEPLOYMENT.md", "Deployment Guide (DEPLOYMENT.md)", "ops_guide", ["deploy", "release", "rollback"]),
        ("TROUBLESHOOTING.md", "Troubleshooting & Known Errors (TROUBLESHOOTING.md)", "known_error", ["troubleshooting", "known_error", "triage"]),
        ("docs/runbooks/rollback.md", "Release Rollback Procedure", "ops_guide", ["rollback", "release", "recovery"]),
    ):
        abs_doc = os.path.join(root, rel_doc)
        if os.path.isfile(abs_doc):
            summary = _extract_custom_doc_summary(abs_doc)
            if summary:
                doc_candidates.append((rel_doc, label, ntype, tags, summary))

    for sub_dir, ntype, tag in (("docs/ops", "ops_guide", "ops"), ("docs/runbooks", "ops_guide", "runbook")):
        abs_sub = os.path.join(root, sub_dir)
        if os.path.isdir(abs_sub):
            for fn in sorted(os.listdir(abs_sub))[:6]:
                if fn.endswith(".md"):
                    rel_doc = f"{sub_dir}/{fn}"
                    if any(d[0] == rel_doc for d in doc_candidates):
                        continue
                    summary = _extract_custom_doc_summary(os.path.join(abs_sub, fn))
                    if summary:
                        doc_candidates.append((rel_doc, f"Ops Doc: {fn}", ntype, [tag, "docs"], summary))

    for rel_doc, title, ntype, tags, summary in doc_candidates[:8]:
        discovered.append({
            "node_id": _stable_id("DOC", rel_doc),
            "node_type": ntype,
            "service_id": "",
            "title": title,
            "summary": summary,
            "file_path": rel_doc,
            "tags": sorted(set(tags)),
            "review_sla_days": DEFAULT_REVIEW_SLA_DAYS,
        })

    # Merge preserving user edits on already existing node_ids
    merged = dict(existing_nodes)
    new_count = 0
    for item in discovered:
        nid = item["node_id"]
        if nid not in merged:
            merged[nid] = item
            new_count += 1

    ordered_nodes = [merged[k] for k in sorted(merged.keys())]
    sync_res = None
    if not dry_run and ordered_nodes:
        os.makedirs(os.path.dirname(seed_path), exist_ok=True)
        with open(seed_path, "w", encoding="utf-8") as f:
            yaml.dump(
                {"version": "2.0", "nodes": ordered_nodes},
                f,
                default_flow_style=False,
                allow_unicode=True,
                sort_keys=False,
            )
        sync_res = sync_seed_file(seed_file=seed_path, project_root=root, db_path=resolved_db)

    return {
        "status": "dry_run" if dry_run else "seeded",
        "seed_file": os.path.relpath(seed_path, root).replace("\\", "/"),
        "discovered_count": len(discovered),
        "added_count": new_count,
        "total_seed_nodes": len(ordered_nodes),
        "sync_result": sync_res,
        "nodes": ordered_nodes,
    }


def _render_rollback_doc(runtime_mode: str, namespace: str, stack: str, compose_file: str) -> str:
    if runtime_mode == "kubernetes":
        ns = namespace or "default"
        cmd = f"kubectl rollout undo deployment/<service> -n {ns}\nkubectl rollout status deployment/<service> -n {ns} --timeout=120s"
    elif runtime_mode == "docker_compose":
        cf = f"-f {compose_file} " if compose_file else ""
        cmd = f"# Pin IMAGE_TAG to previous stable version in .env\ndocker compose {cf}up -d --no-deps --force-recreate <service>"
    elif runtime_mode == "docker_swarm":
        pref = f"{stack}_" if stack else ""
        cmd = f"docker service rollback {pref}<service>\ndocker service ps {pref}<service>"
    elif runtime_mode == "systemd":
        cmd = "# Repoint release symlink to previous artifact\nsystemctl restart <service>\nsystemctl is-active <service>"
    else:
        cmd = "# Revert git release tag / re-pin previous known-good package version\ngit tag -l --sort=-creatordate | head -n 5"

    return (
        f"# Release Rollback Procedure ({runtime_mode})\n\n"
        "> Generated by `ngpowers pslc onboard`. Customize service-specific DB migration and verification notes.\n\n"
        "## 1. Standard Rollback Command\n\n"
        f"```bash\n{cmd}\n```\n\n"
        "## 2. Post-Rollback Verification\n\n"
        "- Verify service health & error rate via `ngpowers change verify-deploy --service <service> --json`.\n"
        "- Capture diagnostics via `ngpowers ops-triage --service <service> --connector all --json`.\n"
        "- Open an incident and emit PDLC regression feedback if rollback was triggered by a production defect.\n"
    )


def _render_custom_runbooks_for_service(
    service_id: str,
    runtime_mode: str,
    namespace: str,
    stack: str,
    compose_file: str,
    verify_cmd: str,
    protected_processes: List[str],
    project_root: str,
    apply: bool,
) -> List[Dict[str, Any]]:
    fw_root = get_framework_root()
    tpl_entries = _RUNTIME_TEMPLATE_FILES.get(runtime_mode, _RUNTIME_TEMPLATE_FILES["release_artifact"])
    custom_dir = os.path.join(project_root, ".ngpowers", "runbooks", "custom")
    created_or_existing: List[Dict[str, Any]] = []

    eff_ns = namespace or "default"
    eff_stack = stack or "app"
    eff_cf = compose_file or "docker-compose.yml"
    eff_vcmd = verify_cmd or "ngpowers doctor --json"

    for tpl_rel, out_name_tpl in tpl_entries:
        tpl_abs = os.path.join(fw_root, "templates", "runbooks", "profiles", tpl_rel)
        if not os.path.isfile(tpl_abs):
            continue
        out_name = out_name_tpl.format(service=service_id)
        out_abs = os.path.join(custom_dir, out_name)
        rb_id = os.path.splitext(out_name)[0]
        existed = os.path.isfile(out_abs)

        if not existed and apply:
            with open(tpl_abs, "r", encoding="utf-8") as f:
                raw_txt = f.read()
            rendered = (
                raw_txt.replace("{service}", service_id)
                .replace("{namespace}", eff_ns)
                .replace("{stack}", eff_stack)
                .replace("{compose_file}", eff_cf)
                .replace("{verify_cmd}", eff_vcmd)
            )
            doc = yaml.safe_load(rendered) or {}
            if protected_processes and runtime_mode in CLUSTER_OR_SERVER_MODES:
                merged_prot = sorted({str(p).lower() for p in (doc.get("protected_processes") or [])} | {p.lower() for p in protected_processes})
                doc["protected_processes"] = merged_prot
            os.makedirs(custom_dir, exist_ok=True)
            with open(out_abs, "w", encoding="utf-8") as f:
                yaml.dump(doc, f, default_flow_style=False, allow_unicode=True, sort_keys=False)

        created_or_existing.append({
            "runbook_id": rb_id,
            "path": os.path.relpath(out_abs, project_root).replace("\\", "/"),
            "action": "existing" if existed else ("created" if apply else "planned"),
        })
    return created_or_existing


def _resolve_target_services(project_root: str, explicit_services: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Determines services to onboard from explicit list, existing passports, config components, or project name."""
    root = os.path.abspath(project_root)
    cfg = load_config(root)
    comps = get_components(root) or {}

    if explicit_services:
        out = []
        for s in explicit_services:
            sid = _safe_slug(s)
            meta = comps.get(sid) if isinstance(comps, dict) and isinstance(comps.get(sid), dict) else {}
            out.append({"service_id": sid, "test_cmd": str(meta.get("test_cmd") or meta.get("build_cmd") or "")})
        return out

    found: Dict[str, Dict[str, Any]] = {}
    svc_dir = os.path.join(root, ".ngpowers", "services")
    if os.path.isdir(svc_dir):
        for fn in sorted(os.listdir(svc_dir)):
            if fn.endswith((".yml", ".yaml")):
                sid = _safe_slug(os.path.splitext(fn)[0])
                found[sid] = {"service_id": sid, "test_cmd": ""}

    if isinstance(comps, dict):
        for cname, cmeta in comps.items():
            if not isinstance(cmeta, dict):
                continue
            sid = _safe_slug(cname)
            found.setdefault(sid, {"service_id": sid, "test_cmd": ""})
            vcmd = str(cmeta.get("test_cmd") or cmeta.get("build_cmd") or "").strip()
            if vcmd:
                found[sid]["test_cmd"] = vcmd

    if not found:
        proj_name = str((cfg.get("project") or {}).get("name") or os.path.basename(root) or "core-service")
        sid = _safe_slug(proj_name, fallback="core-service")
        found[sid] = {"service_id": sid, "test_cmd": ""}

    return [found[k] for k in sorted(found.keys())]


def run_pslc_onboard(
    project_root: Optional[str] = None,
    runtime_mode: str = "",
    namespace: str = "",
    stack: str = "",
    compose_file: str = "",
    owner: str = "",
    apply: bool = False,
    services: Optional[List[str]] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Day 0 Operational Onboarding: populates local_commands, Git-as-Code service passports,
    runtime-specific custom APPROVED runbooks, rollback doc, Knowledge Mesh seed, and runs ORR + dry-run checks.
    """
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    cfg = load_config(root)
    prof = load_profile(root)
    detected = detect_runtime_topology(root)

    existing_rt = (cfg.get("pslc") or {}).get("runtime") or {}
    eff_mode = (runtime_mode or existing_rt.get("mode") or "").strip().lower()
    if not eff_mode:
        eff_mode = "release_artifact" if detected["primary_mode"] == "local_only" else detected["primary_mode"]
    if eff_mode not in RUNTIME_MODES:
        return {"status": "error", "message": f"Unsupported runtime mode '{eff_mode}'. Valid: {', '.join(RUNTIME_MODES)}"}

    eff_ns = (namespace or existing_rt.get("namespace") or detected.get("namespace_hint") or ("default" if eff_mode == "kubernetes" else "")).strip()
    eff_stack = (stack or existing_rt.get("stack") or ("app" if eff_mode == "docker_swarm" else "")).strip()
    eff_cf = (compose_file or existing_rt.get("compose_file") or detected.get("compose_file") or "").strip()
    eff_owner = (owner or os.environ.get("USER") or os.environ.get("USERNAME") or "maintainer").strip()
    org_mode = str(prof.get("org_mode", "small_team")).strip().lower()
    min_bf_default = 1 if org_mode == "solo" else None

    has_logs_dir = os.path.isdir(os.path.join(root, "logs"))
    suggested_cmds = build_default_local_commands(
        eff_mode,
        namespace=eff_ns,
        stack=eff_stack,
        compose_file=eff_cf,
        has_logs_dir=has_logs_dir,
    )

    pslc_cfg = cfg.setdefault("pslc", {})
    cc_cfg = pslc_cfg.setdefault("context_connectors", {})
    curr_cmds = cc_cfg.get("local_commands") if isinstance(cc_cfg.get("local_commands"), dict) else {}
    merged_cmds = dict(curr_cmds)
    added_cmds = []
    for k, v in suggested_cmds.items():
        if k not in merged_cmds:
            merged_cmds[k] = v
            added_cmds.append(k)

    # 1. Update .ngpowers/config.yml non-destructively
    if apply:
        pslc_cfg["runtime"] = {
            "mode": eff_mode,
            "namespace": eff_ns,
            "stack": eff_stack,
            "compose_file": eff_cf,
            "deploy_target": str(existing_rt.get("deploy_target") or "local"),
        }
        orr_cfg = pslc_cfg.setdefault("orr", {})
        if orr_cfg.get("min_bus_factor") is None and min_bf_default is not None:
            orr_cfg["min_bus_factor"] = min_bf_default
        cc_cfg["local_commands"] = merged_cmds

        from ngpowers.core.config import dump_project_config_yaml
        cfg_path = resolve_config_path(root)
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(dump_project_config_yaml(cfg))

    # 2. Ensure docs/runbooks/rollback.md exists
    rollback_rel = "docs/runbooks/rollback.md"
    rollback_abs = os.path.join(root, rollback_rel)
    rollback_action = "existing" if os.path.isfile(rollback_abs) else ("created" if apply else "planned")
    if apply and not os.path.isfile(rollback_abs):
        os.makedirs(os.path.dirname(rollback_abs), exist_ok=True)
        with open(rollback_abs, "w", encoding="utf-8") as f:
            f.write(_render_rollback_doc(eff_mode, eff_ns, eff_stack, eff_cf))

    # 3. Services & custom runbooks
    target_services = _resolve_target_services(root, explicit_services=services)
    prot_hints = list(detected.get("protected_process_hints") or [])
    if eff_mode in CLUSTER_OR_SERVER_MODES and not prot_hints:
        prot_hints = ["postgres", "postgresql", "redis-server", "sshd"]

    service_results: List[Dict[str, Any]] = []
    dry_run_results: List[Dict[str, Any]] = []
    orr_results: List[Dict[str, Any]] = []

    for svc_meta in target_services:
        sid = svc_meta["service_id"]
        vcmd = svc_meta.get("test_cmd") or "ngpowers doctor --json"
        rbs = _render_custom_runbooks_for_service(
            service_id=sid,
            runtime_mode=eff_mode,
            namespace=eff_ns,
            stack=eff_stack,
            compose_file=eff_cf,
            verify_cmd=vcmd,
            protected_processes=prot_hints if eff_mode in CLUSTER_OR_SERVER_MODES else [],
            project_root=root,
            apply=apply,
        )
        rb_ids = [r["runbook_id"] for r in rbs]

        passport_abs = os.path.join(root, ".ngpowers", "services", f"{sid}.yml")
        p_existed = os.path.isfile(passport_abs)
        if apply and not p_existed:
            os.makedirs(os.path.dirname(passport_abs), exist_ok=True)
            is_art = eff_mode in ("release_artifact", "local_dev")
            passport_doc: Dict[str, Any] = {
                "service_id": sid,
                "owner": eff_owner,
                "lifecycle_stage": "incubating",
                "tier": "tier2_standard" if is_art else "tier1_high",
                "criticality": "medium" if is_art else "high",
                "slo": (
                    {"availability_pct": 99.5, "error_rate_pct": 0.5}
                    if is_art
                    else {"availability_pct": 99.9, "latency_p99_ms": 250, "error_rate_pct": 0.1}
                ),
                "error_budget_policy": {
                    "window_days": 30,
                    "slo_availability_pct": 99.5 if is_art else 99.9,
                    "burn_freeze_threshold_pct": 100,
                },
                "dependencies": {"upstream": [], "downstream_consumers": []},
                "protected_processes": [] if is_art else prot_hints,
                "runbook_refs": rb_ids or ["base-service-restart"],
                "rollback_plan_ref": rollback_rel,
                "observability": (
                    {"verify_cmd": vcmd, "release_verify_cmd": vcmd}
                    if is_art
                    else {"health_endpoint": "/healthz", "metrics_endpoint": "/metrics", "alerts_ref": f"alerts/{sid}.yml"}
                ),
                "disaster_recovery": (
                    {"rpo_minutes": None, "rto_minutes": None}
                    if is_art
                    else {"rpo_minutes": 15, "rto_minutes": 30}
                ),
                "sunset_plan_ref": "",
            }
            if org_mode == "solo":
                passport_doc["min_bus_factor"] = 1
            with open(passport_abs, "w", encoding="utf-8") as f:
                yaml.dump(passport_doc, f, default_flow_style=False, allow_unicode=True, sort_keys=False)

        service_results.append({
            "service_id": sid,
            "passport_path": os.path.relpath(passport_abs, root).replace("\\", "/"),
            "passport_action": "existing" if p_existed else ("created" if apply else "planned"),
            "runbooks": rbs,
        })

    # 4. Sync passports, seed Knowledge Mesh, dry-run custom runbooks & evaluate ORR
    sync_res = None
    km_res = seed_deterministic_knowledge(project_root=root, db_path=resolved_db, dry_run=not apply)
    if apply:
        sync_res = sync_all_service_passports(project_root=root, db_path=resolved_db)
        for sres in service_results:
            sid = sres["service_id"]
            for rb in sres["runbooks"]:
                dr = execute_runbook(
                    rb["runbook_id"],
                    target_process=sid,
                    target_env="local",
                    dry_run=True,
                    project_root=root,
                    db_path=resolved_db,
                )
                dry_run_results.append({"runbook_id": rb["runbook_id"], "status": dr.get("status")})
            orr = evaluate_orr(sid, strict=False, project_root=root, db_path=resolved_db)
            orr_results.append({
                "service_id": sid,
                "orr_status": orr.get("orr_status"),
                "orr_score": orr.get("orr_score"),
                "blocking_gaps": orr.get("blocking_gaps", []),
                "warnings": orr.get("warnings", []),
            })

    unintegrated = [
        {"file": f, "template": _suggest_ci_template(f)}
        for f in (detected.get("unintegrated_deploy_files") or [])
    ]

    return {
        "status": "applied" if apply else "dry_run",
        "runtime": {
            "mode": eff_mode,
            "namespace": eff_ns,
            "stack": eff_stack,
            "compose_file": eff_cf,
            "detected_primary": detected["primary_mode"],
            "ambiguous": detected["ambiguous"],
            "recommend_pdlc_only": detected["recommend_pdlc_only"],
            "grill_me_hints": detected["grill_me_hints"],
        },
        "connectors_added": added_cmds,
        "local_commands": merged_cmds,
        "rollback_doc": {"path": rollback_rel, "action": rollback_action},
        "services": service_results,
        "passport_sync": sync_res,
        "knowledge_seed": {
            "seed_file": km_res["seed_file"],
            "discovered_count": km_res["discovered_count"],
            "total_seed_nodes": km_res["total_seed_nodes"],
        },
        "runbook_dry_runs": dry_run_results,
        "orr_summary": orr_results,
        "unintegrated_deploy_files": unintegrated,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers AI-PSLC Onboarding, Completeness Doctor & Knowledge Seeder")
    parser.add_argument("action", choices=["onboard", "doctor", "seed-knowledge", "detect-runtime"], default="doctor", nargs="?")
    parser.add_argument("--dir", "--target", dest="target_dir", default=None, help="Target project root")
    parser.add_argument("--runtime", default="", choices=("",) + RUNTIME_MODES, help="Explicit PSLC runtime mode")
    parser.add_argument("--namespace", default="", help="Kubernetes namespace")
    parser.add_argument("--stack", default="", help="Docker Swarm stack name")
    parser.add_argument("--compose-file", default="", help="Docker Compose manifest path")
    parser.add_argument("--owner", default="", help="Default accountable owner for generated passports")
    parser.add_argument("--services", nargs="*", default=[], help="Explicit service IDs to onboard")
    parser.add_argument("--apply", action="store_true", help="Write configs, passports, custom runbooks, and Knowledge seed (required for 'onboard'; 'seed-knowledge' writes by default unless '--dry-run' is passed)")
    parser.add_argument("--dry-run", action="store_true", help="Preview onboarding plan without modifying disk")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if PSLC doctor finds any gaps")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are mutually exclusive")

    root = os.path.abspath(args.target_dir or get_project_root())

    if args.action == "detect-runtime":
        res = detect_runtime_topology(root)
    elif args.action == "doctor":
        res = check_pslc_completeness(project_root=root)
    elif args.action == "seed-knowledge":
        res = seed_deterministic_knowledge(project_root=root, dry_run=args.dry_run)
    else:
        should_apply = bool(args.apply) and not bool(args.dry_run)
        res = run_pslc_onboard(
            project_root=root,
            runtime_mode=args.runtime,
            namespace=args.namespace,
            stack=args.stack,
            compose_file=args.compose_file,
            owner=args.owner,
            apply=should_apply,
            services=args.services or None,
        )

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(res, indent=2, ensure_ascii=False))

    if isinstance(res, dict):
        if res.get("status") == "error":
            sys.exit(1)
        if args.action == "doctor" and args.strict and not res.get("healthy", True):
            sys.exit(1)


if __name__ == "__main__":
    main()
