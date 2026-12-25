#!/usr/bin/env python3
"""
context_slice.py - Wave-based Context Slicer for Token Efficiency.
Delivers minimal, strictly phase-tailored context payload for AI agents (Phase 0 through Phase 4), saving up to 70% of tokens.
"""

import os
import sys
import json
import argparse

from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_component_scope,
    get_component_spec,
    get_project_root,
    load_config,
    resolve_task_source_spec,
)
from ngpowers.core.state_db import StateDB, resolve_db_path

def get_phase_context_payload(task_id, phase, service=None, project_root=None, db_path=None, max_tokens=8000):
    if not project_root:
        project_root = get_project_root()
    if not db_path:
        db_path = resolve_db_path(project_root=project_root)

    db = StateDB(db_path)
    res = db.get_artifact_dir(task_id)

    if res.get("status") != "success":
        return {
            "status": "error",
            "message": f"Task {task_id} not registered in state.db"
        }

    artifact_rel = res["artifact_dir"]
    artifact_dir = os.path.join(project_root, artifact_rel)

    payload_sections = []
    header = f"=== NGPowers Wave-Based Context Payload (Task: {task_id} | Phase {phase}"
    if service:
        header += f" | Service: {service}"
    header += ") ==="
    payload_sections.append(header)

    def read_file_safe(path):
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read().strip()
        return ""

    if phase == 0:
        # Phase 0 Purpose: Return purpose.md only
        purpose_txt = read_file_safe(os.path.join(artifact_dir, "purpose.md"))
        payload_sections.append("## Business Purpose & User Stories (Phase 0)")
        payload_sections.append(purpose_txt or "purpose.md not yet drafted.")

    elif phase == 1:
        # Phase 1 PRD: Return prd.md only
        prd_txt = read_file_safe(os.path.join(artifact_dir, "prd.md"))
        payload_sections.append("## Technical Requirements & Delta Specs (Phase 1)")
        payload_sections.append(prd_txt or "prd.md not yet drafted.")

    elif phase == 2:
        # Phase 2 Plan: Return task.md checklist only
        task_txt = read_file_safe(os.path.join(artifact_dir, "task.md"))
        payload_sections.append("## Execution Plan Checklist (Phase 2)")
        payload_sections.append(task_txt or "task.md not yet drafted.")

    elif phase == 3:
        # Phase 3 Coder: Return active task.md checklist + Delta Spec file pointers (prd.md or epic_slice source_spec)
        task_txt = read_file_safe(os.path.join(artifact_dir, "task.md"))
        prd_txt = read_file_safe(os.path.join(artifact_dir, "prd.md"))
        spec_source_txt = prd_txt
        spec_source_label = ""
        fallback_limit = 500
        if not prd_txt:
            source_spec = resolve_task_source_spec(
                artifact_dir,
                project_root=project_root,
                task_id=task_id,
                db=db,
            )
            if source_spec:
                spec_abs = source_spec if os.path.isabs(source_spec) else os.path.join(project_root, source_spec)
                if os.path.isfile(spec_abs):
                    spec_source_txt = read_file_safe(spec_abs)
                    spec_source_label = source_spec.replace("\\", "/")
                    fallback_limit = 800

        # Extract delta / in-scope section from PRD or source_spec
        delta_section = ""
        if spec_source_txt:
            import re as _re
            parts = _re.split(r"(?m)^(?=##\s)", spec_source_txt)
            for p in parts:
                first_line = p.splitlines()[0].lower() if p.splitlines() else ""
                if (
                    ("delta specs" in first_line)
                    or ("дельта-спецификац" in first_line)
                    or ("in-scope" in first_line)
                    or ("## 1.1" in first_line and "delta" in p.lower())
                ):
                    delta_section = p.strip()
                    break

        payload_sections.append("## Active Implementation Checklist (Phase 3)")
        payload_sections.append(task_txt or "task.md missing.")
        delta_heading = (
            f"\n## Target Files To Modify (Delta Spec: `{spec_source_label}`)"
            if spec_source_label
            else "\n## Target Files To Modify (Delta Spec)"
        )
        payload_sections.append(delta_heading)
        payload_sections.append(delta_section or spec_source_txt[:fallback_limit])

    elif phase == 4:
        # Phase 4 Verify: Return walkthrough.md + open QA defects / security vulns
        walkthrough_txt = read_file_safe(os.path.join(artifact_dir, "walkthrough.md"))
        defects = db.get_defects(task_id, status="open")
        vulns = db.get_vulnerabilities(task_id, status="open")

        payload_sections.append("## Phase 4 Verification Report & Walkthrough")
        payload_sections.append(walkthrough_txt or "walkthrough.md missing.")

        if defects:
            payload_sections.append(f"\n## Open QA Defects ({len(defects)})")
            for d in defects:
                d_id = d.get("id", d.get("defect_id", "?"))
                d_loc = f"{d.get('file_path', '')}:{d.get('line_number', '')}".strip(":")
                d_desc = d.get("description") or d.get("title") or "No description"
                loc_prefix = f"`{d_loc}` — " if d_loc else ""
                payload_sections.append(f"  * [DEF-{d_id}] {loc_prefix}{d_desc}")
        if vulns:
            payload_sections.append(f"\n## Open CISO Vulnerabilities ({len(vulns)})")
            for v in vulns:
                v_id = v.get("id", v.get("vuln_id", "?"))
                v_sev = str(v.get("severity", "unknown")).upper()
                v_loc = f"{v.get('file_path', '')}:{v.get('line_number', '')}".strip(":")
                v_desc = v.get("description") or v.get("title") or "No description"
                loc_prefix = f"`{v_loc}` — " if v_loc else ""
                payload_sections.append(f"  * [VULN-{v_id} | {v_sev}] {loc_prefix}{v_desc}")

    low_priority_sections = []

    if service:
        scope = get_component_scope(service, project_root)
        spec_path = get_component_spec(service, project_root)
        payload_sections.append(f"\n## Service Scoping: `{service}`")
        payload_sections.append(f"* **Resolved Component Paths:** {', '.join(scope)}")
        # Include local component AGENTS.md if present (excluding root AGENTS.md to avoid duplication)
        seen_comp_docs = set()
        proj_abs = os.path.normcase(os.path.abspath(project_root))
        for sp in scope:
            comp_abs = sp if os.path.isabs(sp) else os.path.join(project_root, sp)
            comp_abs_norm = os.path.normcase(os.path.abspath(comp_abs))
            if comp_abs_norm == proj_abs:
                continue
            local_agents = os.path.join(comp_abs, "AGENTS.md")
            local_norm = os.path.normcase(os.path.abspath(local_agents))
            if os.path.isfile(local_agents) and local_norm not in seen_comp_docs:
                seen_comp_docs.add(local_norm)
                local_txt = read_file_safe(local_agents)[:1600]
                if local_txt:
                    rel_doc = os.path.relpath(local_agents, project_root).replace("\\", "/")
                    payload_sections.append(f"### Local Component Instructions (`{rel_doc}`)\n{local_txt}")
        if spec_path and os.path.isfile(spec_path):
            spec_snippet = read_file_safe(spec_path)[:1200]
            low_priority_sections.append(
                f"* **Living Spec ({os.path.relpath(spec_path, project_root)}):**\n```markdown\n{spec_snippet}\n```"
            )

    # Inject open OpsFeedback warnings & hotspot files from PSLC Bridge if any
    if phase >= 1:
        try:
            from ngpowers.ops.pslc_bridge import get_service_ops_warnings
            ops_info = get_service_ops_warnings(service_id=service or "", project_root=project_root, db_path=db_path)
            if ops_info.get("open_ops_warnings") or ops_info.get("hotspot_files"):
                ops_lines = ["\n## PSLC Operational Warnings & Hotspot Files"]
                for w in ops_info.get("open_ops_warnings", [])[:5]:
                    ops_lines.append(f"  * [{w['scenario_id']}] ({w['category']}): {w['summary']} -> {w['delta_path']}")
                for hs in ops_info.get("hotspot_files", [])[:5]:
                    ops_lines.append(f"  * Hotspot `{hs['file']}` ({hs['incident_hits']} incident hit(s))")
                low_priority_sections.append("\n".join(ops_lines))
        except Exception:
            pass

    # Inject configured context_overlays (e.g. architecture/team markdown overlays) safely
    try:
        overlays = load_config(project_root).get("context_overlays") or []
        overlay_chunks = []
        for rel_ov in overlays[:5]:
            ov_str = str(rel_ov).strip()
            if not ov_str:
                continue
            ov_abs = os.path.abspath(os.path.join(project_root, ov_str))
            if os.path.commonpath([ov_abs, os.path.abspath(project_root)]) == os.path.abspath(project_root) and os.path.isfile(ov_abs):
                txt = read_file_safe(ov_abs)[:800]
                if txt:
                    overlay_chunks.append(f"### `{ov_str}`\n{txt}")
        if overlay_chunks:
            low_priority_sections.append("## Context Overlays\n" + "\n\n".join(overlay_chunks))
    except (OSError, ValueError) as exc:
        print(f"Warning: Context overlay load error: {exc}", file=sys.stderr)

    budget_tokens = max(50, int(max_tokens or 8000))
    max_chars = budget_tokens * 4

    context_str = "\n\n".join(payload_sections)
    for sec in low_priority_sections:
        candidate = f"{context_str}\n\n{sec}" if context_str else sec
        if len(candidate) <= max_chars:
            context_str = candidate
        else:
            break

    truncated = False
    if len(context_str) > max_chars:
        truncated = True
        suffix = f"\n... [TRUNCATED to max_tokens={budget_tokens}]"
        keep = max(0, max_chars - len(suffix))
        context_str = context_str[:keep].rstrip() + suffix

    return {
        "status": "success",
        "task_id": task_id,
        "phase": phase,
        "service": service,
        "max_tokens": budget_tokens,
        "truncated": truncated,
        "payload": context_str,
        "character_count": len(context_str),
        "estimated_tokens": len(context_str) // 4
    }

def main():
    parser = argparse.ArgumentParser(description="Wave-based Context Slicer for Token Efficiency.")
    parser.add_argument("--task", required=True, help="Task ID")
    parser.add_argument("--phase", type=int, required=True, choices=[0, 1, 2, 3, 4], help="Phase number (0..4)")
    parser.add_argument("--service", help="Optional target component/service name")
    parser.add_argument("--max-tokens", type=int, default=8000, help="Hard token budget (default: 8000)")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    res = get_phase_context_payload(args.task, args.phase, service=args.service, max_tokens=args.max_tokens)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(res.get("payload", res.get("message")))

if __name__ == "__main__":
    main()
