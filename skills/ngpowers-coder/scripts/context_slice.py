#!/usr/bin/env python3
"""
context_slice.py - Wave-based Context Slicer for Token Efficiency.
Delivers minimal, strictly phase-tailored context payload for AI agents (Phase 0 through Phase 4), saving up to 70% of tokens.
"""

import os
import sys
import json
import argparse

def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
from load_config import get_project_root, get_component_scope, get_component_spec, bootstrap_framework_paths
from state_db import StateDB, resolve_db_path

def get_phase_context_payload(task_id, phase, service=None, project_root=None, db_path=None):
    if not project_root:
        project_root = get_project_root()
    if not db_path:
        db_path = resolve_db_path()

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
        # Phase 3 Coder: Return active task.md checklist + Delta Spec file pointers
        task_txt = read_file_safe(os.path.join(artifact_dir, "task.md"))
        prd_txt = read_file_safe(os.path.join(artifact_dir, "prd.md"))

        # Extract only delta section from PRD
        delta_section = ""
        if "## 1.1" in prd_txt or "Delta Specs" in prd_txt:
            parts = prd_txt.split("## ")
            for p in parts:
                if "Delta Specs" in p or "Дельта-спецификация" in p:
                    delta_section = "## " + p
                    break

        payload_sections.append("## Active Implementation Checklist (Phase 3)")
        payload_sections.append(task_txt or "task.md missing.")
        payload_sections.append("\n## Target Files To Modify (Delta Spec)")
        payload_sections.append(delta_section or prd_txt[:500])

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
                payload_sections.append(f"  * [{d['defect_id']}] {d['title']} ({d['severity']})")
        if vulns:
            payload_sections.append(f"\n## Open CISO Vulnerabilities ({len(vulns)})")
            for v in vulns:
                payload_sections.append(f"  * [{v['vuln_id']}] {v['title']} ({v['severity']})")

    if service:
        scope = get_component_scope(service, project_root)
        spec_path = get_component_spec(service, project_root)
        payload_sections.append(f"\n## Service Scoping: `{service}`")
        payload_sections.append(f"* **Resolved Component Paths:** {', '.join(scope)}")
        if spec_path and os.path.isfile(spec_path):
            spec_snippet = read_file_safe(spec_path)[:1200]
            payload_sections.append(f"* **Living Spec ({os.path.relpath(spec_path, project_root)}):**\n```markdown\n{spec_snippet}\n```")

    context_str = "\n\n".join(payload_sections)

    return {
        "status": "success",
        "task_id": task_id,
        "phase": phase,
        "service": service,
        "payload": context_str,
        "character_count": len(context_str),
        "estimated_tokens": len(context_str) // 4
    }

def main():
    parser = argparse.ArgumentParser(description="Wave-based Context Slicer for Token Efficiency.")
    parser.add_argument("--task", required=True, help="Task ID")
    parser.add_argument("--phase", type=int, required=True, choices=[0, 1, 2, 3, 4], help="Phase number (0..4)")
    parser.add_argument("--service", help="Optional target component/service name")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    res = get_phase_context_payload(args.task, args.phase, service=args.service)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(res.get("payload", res.get("message")))

if __name__ == "__main__":
    main()
