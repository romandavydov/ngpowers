#!/usr/bin/env python3
"""
context_slice.py - Wave-based Context Slicer for Token Efficiency.
Delivers minimal, strictly phase-tailored context payload for AI agents (Phase 0 through Phase 4), saving up to 70% of tokens.
"""

import os
import sys
import json
import argparse
from state_db import StateDB, resolve_db_path

def get_project_root():
    curr = os.path.abspath(os.path.dirname(__file__))
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".git")):
            return curr
        curr = os.path.dirname(curr)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

def get_phase_context_payload(task_id, phase, project_root=None, db_path=None):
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
    payload_sections.append(f"=== NGPowers Wave-Based Context Payload (Task: {task_id} | Phase {phase}) ===")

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

    context_str = "\n\n".join(payload_sections)

    return {
        "status": "success",
        "task_id": task_id,
        "phase": phase,
        "payload": context_str,
        "character_count": len(context_str),
        "estimated_tokens": len(context_str) // 4
    }

def main():
    parser = argparse.ArgumentParser(description="Wave-based Context Slicer for Token Efficiency.")
    parser.add_argument("--task", required=True, help="Task ID")
    parser.add_argument("--phase", type=int, required=True, choices=[0, 1, 2, 3, 4], help="Phase number (0..4)")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    res = get_phase_context_payload(args.task, args.phase)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(res.get("payload", res.get("message")))

if __name__ == "__main__":
    main()
