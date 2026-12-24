#!/usr/bin/env python3
"""
validate_security_audit.py - Anti-Rubber-Stamp CISO Security Audit Gate & CISO -> Product Owner Bridge.
Enforces Cloudflare/Trail-of-Bits-grade deterministic validation over semantic audit reports:
1. Coverage Ledger completeness (100% high+medium risk in `maximum`, 100% high_risk in `balanced`).
2. Anti-Rubber-Stamp check (blocks generic "ok / looks fine" reviews lacking concrete checked_controls & 4 hunters).
3. Evidence & Proof enforcement for every `confirmed` finding (file, line, CWE, OWASP, attack_path, skeptic_verdict,
   variant_search_done, remediation, and negative_test_ref for blocking findings when require_negative_security_tests is true).
4. Zero-Theater scanner completeness check (`missing_scanners` blocks in `maximum` unless active POL-SEC-001 risk_acceptance).
5. Logs `CRITICAL`/`HIGH` to `state.db -> vulnerabilities`, feeds `MEDIUM`/`LOW`/`needs_validation`/`missing_scanners`
   into `state.db -> product_signals` for Product Owner Backlog, and records strictness downgrades in `audit.jsonl`.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ngpowers.core.config import bootstrap_framework_paths, get_project_root, get_security_config
from ngpowers.observability.models import make_signal as _make_signal
from ngpowers.ops.observability_connectors import persist_signals
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

REQUIRED_HUNTERS_MAX = {
    "hunter_a_authz_idor",
    "hunter_b_taint_injection",
    "hunter_c_business_logic_race",
    "hunter_d_supply_iac_ai",
}

RUBBER_STAMP_RE = re.compile(
    r"^(?:ok|lgtm|clean|pass(?:ed)?|looks\s+(?:good|fine)|no\s+issues?(?:\s+found)?|checked|n/?a)\.?$",
    re.IGNORECASE,
)


def _has_active_risk_acceptance(db: StateDB, policy_id: str, task_id: str) -> bool:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    row = db.run_query(
        "SELECT 1 FROM risk_acceptances WHERE policy_id = ? AND status = 'active' AND expires_at >= ? AND (task_id = '' OR task_id = ?) LIMIT 1;",
        (policy_id, today, task_id or ""),
        fetch_all=False,
    )
    return bool(row)


def _resolve_effective_strictness(
    requested_strictness: Optional[str],
    sec_cfg: Dict[str, Any],
    ledger: Optional[Dict[str, Any]],
) -> tuple[str, str]:
    """Resolve effective CISO strictness, failing closed to `maximum` when risk signals are present."""
    raw = (requested_strictness or sec_cfg.get("strictness") or "maximum").strip().lower()
    summary = ledger.get("summary") if isinstance(ledger, dict) and isinstance(ledger.get("summary"), dict) else {}
    ledger_units = (ledger.get("units") or ledger.get("coverage_ledger") or []) if isinstance(ledger, dict) else []
    has_high_risk = any(isinstance(u, dict) and u.get("risk_tier") == "high_risk" for u in ledger_units)
    has_removed = int(summary.get("removed_security_controls_count") or 0) > 0
    is_diff = summary.get("scan_mode") == "differential"
    rec = str(summary.get("recommended_strictness") or "").strip().lower()

    if raw == "adaptive":
        if is_diff and rec in ("maximum", "balanced", "minimal"):
            if has_high_risk or has_removed:
                return "maximum", "adaptive_maximum_fail_closed_high_risk"
            return rec, f"adaptive_{rec}_from_differential_ledger"
        return "maximum", "adaptive_fail_closed_no_diff_ledger"

    if (
        requested_strictness is None
        and bool(sec_cfg.get("risk_adaptive", False))
        and is_diff
        and rec in ("balanced", "minimal")
        and not has_high_risk
        and not has_removed
    ):
        return rec, "risk_adaptive_low_risk_diff"

    return raw, "explicit_or_config"


def validate_security_audit(
    report: Dict[str, Any],
    ledger: Optional[Dict[str, Any]] = None,
    task_id: str = "",
    strictness: Optional[str] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Deterministically validates a semantic CISO audit report and syncs findings to state.db & PO signals."""
    root = os.path.abspath(project_root or get_project_root())
    sec_cfg = get_security_config(root) or {}
    eff_strictness, strictness_reason = _resolve_effective_strictness(strictness, sec_cfg, ledger)
    block_sevs = {str(s).upper() for s in (sec_cfg.get("block_on_severities") or ["CRITICAL", "HIGH"])}
    req_all_scanners = bool(sec_cfg.get("require_all_applicable_scanners", True)) if eff_strictness == "maximum" else False
    req_variants = bool(sec_cfg.get("require_variant_analysis", True)) if eff_strictness in ("maximum", "balanced") else False
    req_neg_tests = bool(sec_cfg.get("require_negative_security_tests", True)) if eff_strictness in ("maximum", "balanced") else False
    sync_po = bool(sec_cfg.get("sync_findings_to_po_backlog", True))

    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    if eff_strictness != "maximum":
        append_audit_event(
            "security_strictness_downgrade",
            {"task_id": task_id, "strictness": eff_strictness, "reason": strictness_reason},
            project_root=root,
        )

    errors: List[str] = []
    warnings: List[str] = []

    # 1. Coverage Ledger Enforcement
    ledger_units = []
    if isinstance(ledger, dict):
        ledger_units = ledger.get("units") or ledger.get("coverage_ledger") or []
    reviewed_units = report.get("reviewed_units") or []
    reviewed_by_file = {
        str(u.get("file", "")).replace("\\", "/"): u
        for u in reviewed_units
        if isinstance(u, dict) and u.get("file")
    }

    required_tiers = {"high_risk", "medium_risk"} if eff_strictness == "maximum" else ({"high_risk"} if eff_strictness == "balanced" else set())
    for unit in ledger_units:
        if not isinstance(unit, dict):
            continue
        u_file = str(unit.get("file", "")).replace("\\", "/")
        u_tier = str(unit.get("risk_tier", "low_risk"))
        if u_tier not in required_tiers:
            continue
        rev = reviewed_by_file.get(u_file)
        if not rev:
            errors.append(f"Coverage Ledger gap: '{u_file}' ({u_tier}) was NOT reviewed in security_audit report.")
            continue
        # Anti-rubber-stamp verification
        controls = rev.get("checked_controls") or []
        notes = str(rev.get("notes") or "").strip()
        if not controls or all(RUBBER_STAMP_RE.match(str(c).strip()) or len(str(c).strip()) < 10 for c in controls):
            errors.append(
                f"Anti-Rubber-Stamp block on '{u_file}': 'checked_controls' must describe concrete verified mechanisms/lines, not generic 'ok/looks fine'."
            )
        if notes and RUBBER_STAMP_RE.match(notes) and len(controls) < 2:
            warnings.append(f"Terse review notes on '{u_file}': add explicit verification reasoning.")

        if eff_strictness == "maximum" and u_tier == "high_risk":
            applied = {str(h).strip() for h in (rev.get("hunters_applied") or [])}
            req_hunters = set(unit.get("required_hunters") or [])
            missing_h = sorted(req_hunters - applied)
            if missing_h:
                errors.append(f"Incomplete hunting on high_risk '{u_file}': missing hunter lenses {missing_h}.")

    # Global 4-Hunter coverage check in maximum/balanced when ledger has units
    if eff_strictness in ("maximum", "balanced") and ledger_units:
        global_hunters = {str(h).strip() for h in (report.get("hunters_executed") or [])}
        if eff_strictness == "maximum":
            missing_global = sorted(REQUIRED_HUNTERS_MAX - global_hunters)
            if missing_global:
                errors.append(f"Maximum strictness requires all 4 Hunter lenses executed; missing: {missing_global}.")

    # 2. Scanner Honesty Check (Zero Theater)
    missing_scanners = report.get("missing_scanners") or []
    po_signals_to_persist: List[Dict[str, Any]] = []

    if missing_scanners:
        names = [m["tool"] if isinstance(m, dict) else str(m) for m in missing_scanners]
        if req_all_scanners:
            if _has_active_risk_acceptance(db, "POL-SEC-001", task_id):
                warnings.append(f"INCOMPLETE_COVERAGE accepted via active POL-SEC-001 risk_acceptance: missing {names}")
            else:
                errors.append(
                    f"INCOMPLETE_COVERAGE (Zero Theater): missing applicable scanners {names} under strictness='maximum'. "
                    "Install scanners or record explicit POL-SEC-001 risk_acceptance."
                )
        else:
            warnings.append(f"INCOMPLETE_COVERAGE_WARNING: missing scanners {names}.")
        if sync_po:
            po_signals_to_persist.append(_make_signal(
                source_type="ciso_audit",
                service_id=str(report.get("service_id") or ""),
                category="quality",
                severity="medium",
                metric_name="missing_security_scanners",
                metric_value=",".join(names),
                summary=f"CISO scanner coverage gap: install missing scanners ({', '.join(names)})",
                evidence_ref=f"ciso_audit:{task_id or 'repo'}",
            ))

    # 3. Validate Findings (Confirmed / Needs Validation / Rejected) + Skeptic FP-Check + Variant Analysis
    findings = report.get("findings") or []
    confirmed_blocking: List[Dict[str, Any]] = []
    confirmed_non_blocking: List[Dict[str, Any]] = []
    needs_validation_items: List[Dict[str, Any]] = []

    for idx, fnd in enumerate(findings, start=1):
        if not isinstance(fnd, dict):
            continue
        status = str(fnd.get("verification_status") or fnd.get("status") or "confirmed").strip().lower()
        sev = str(fnd.get("severity") or "MEDIUM").strip().upper()
        title = str(fnd.get("title") or f"Finding #{idx}").strip()
        fpath = str(fnd.get("file") or "").strip()
        line_num = int(fnd.get("line") or 0)

        if status == "rejected":
            continue
        if status == "needs_validation":
            needs_validation_items.append(fnd)
            if sync_po:
                po_signals_to_persist.append(_make_signal(
                    source_type="ciso_audit",
                    service_id=str(report.get("service_id") or ""),
                    category="quality",
                    severity=sev.lower() if sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW") else "medium",
                    metric_name=str(fnd.get("cwe") or "CISO-NEEDS-VALIDATION"),
                    metric_value=f"{fpath}:{line_num}",
                    summary=f"[CISO needs_validation/{sev}] {title} ({fpath}:{line_num})",
                    evidence_ref=f"{fpath}#L{line_num}" if fpath else f"ciso:{task_id}",
                ))
            continue

        # Confirmed finding validation
        missing_fields = []
        for req_k in ("file", "cwe", "owasp", "attack_path", "remediation"):
            val = str(fnd.get(req_k) or "").strip()
            if not val or RUBBER_STAMP_RE.match(val):
                missing_fields.append(req_k)
        if line_num <= 0:
            missing_fields.append("line")
        if missing_fields:
            errors.append(f"Confirmed finding '{title}' missing mandatory proof fields: {missing_fields}.")

        if req_variants and not bool(fnd.get("variant_search_done")):
            errors.append(f"Confirmed finding '{title}' requires Variant Analysis (`variant_search_done: true`) across the repo.")

        skeptic_verdict = str(fnd.get("skeptic_verdict") or "").strip().lower()
        if skeptic_verdict != "confirmed":
            errors.append(
                f"Confirmed finding '{title}' requires Skeptic FP-Check sign-off ('skeptic_verdict: confirmed')."
            )

        if sev in block_sevs:
            if req_neg_tests:
                neg_ref = str(fnd.get("negative_test_ref") or "").strip()
                if not neg_ref or RUBBER_STAMP_RE.match(neg_ref) or len(neg_ref) < 5:
                    errors.append(
                        f"Confirmed blocking finding '{title}' requires a reproducible negative security test reference ('negative_test_ref' / [SCN-SEC-*])."
                    )
            confirmed_blocking.append(fnd)
        else:
            confirmed_non_blocking.append(fnd)
            if sync_po:
                po_signals_to_persist.append(_make_signal(
                    source_type="ciso_audit",
                    service_id=str(report.get("service_id") or ""),
                    category="quality",
                    severity=sev.lower() if sev in ("MEDIUM", "LOW") else "medium",
                    metric_name=str(fnd.get("cwe") or fnd.get("owasp") or "CISO-TECH-DEBT"),
                    metric_value=f"{fpath}:{line_num}",
                    summary=f"[CISO {sev}] {title} ({fpath}:{line_num})",
                    evidence_ref=f"{fpath}#L{line_num}" if fpath else f"ciso:{task_id}",
                ))

    # Persist CRITICAL/HIGH into state.db -> vulnerabilities
    if task_id and confirmed_blocking:
        task_exists = db.run_query("SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;", (task_id,), fetch_all=False)
        if not task_exists:
            db.init_task(task_id, branch_name="ad-hoc", track="security")
        for fnd in confirmed_blocking:
            db.add_vulnerability(
                task_id=task_id,
                severity=str(fnd.get("severity") or "high").lower(),
                file_path=str(fnd.get("file") or ""),
                line_number=int(fnd.get("line") or 0),
                description=f"[{fnd.get('cwe', 'CWE')}] {fnd.get('title', 'Confirmed Vulnerability')} | Path: {str(fnd.get('attack_path', ''))[:140]}",
            )

    if confirmed_blocking:
        errors.append(f"{len(confirmed_blocking)} confirmed blocking ({'/'.join(sorted(block_sevs))}) vulnerabilities detected.")

    po_sync_res = {"inserted": 0, "existing": 0}
    if sync_po and po_signals_to_persist:
        po_sync_res = persist_signals(po_signals_to_persist, project_root=root, db_path=resolved_db)

    verdict = "BLOCKED" if errors else "PASSED"
    append_audit_event(
        "ciso_security_audit_validated",
        {
            "task_id": task_id,
            "strictness": eff_strictness,
            "verdict": verdict,
            "errors_count": len(errors),
            "confirmed_blocking": len(confirmed_blocking),
            "confirmed_non_blocking": len(confirmed_non_blocking),
            "needs_validation": len(needs_validation_items),
            "po_signals_inserted": po_sync_res.get("inserted", 0),
        },
        project_root=root,
    )

    return {
        "verdict": verdict,
        "strictness": eff_strictness,
        "strictness_reason": strictness_reason,
        "errors": errors,
        "warnings": warnings,
        "counts": {
            "ledger_units": len(ledger_units),
            "reviewed_units": len(reviewed_by_file),
            "confirmed_blocking": len(confirmed_blocking),
            "confirmed_non_blocking": len(confirmed_non_blocking),
            "needs_validation": len(needs_validation_items),
            "missing_scanners": len(missing_scanners),
        },
        "po_backlog_sync": po_sync_res,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Anti-Rubber-Stamp CISO Security Audit Validator")
    parser.add_argument("--report", required=True, help="Path to security_audit.json")
    parser.add_argument("--ledger", default="", help="Optional path to coverage_ledger.json")
    parser.add_argument("--task", default="", help="Optional Task ID for state.db vulnerability registration")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--strictness", default=None, choices=["maximum", "balanced", "minimal", "adaptive"])
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 when verdict is BLOCKED")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    with open(args.report, "r", encoding="utf-8") as f:
        rep_data = json.load(f)
    led_data = None
    if args.ledger and os.path.isfile(args.ledger):
        with open(args.ledger, "r", encoding="utf-8") as f:
            led_data = json.load(f)

    res = validate_security_audit(
        report=rep_data,
        ledger=led_data,
        task_id=args.task,
        strictness=args.strictness,
        project_root=args.project_root,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if args.strict and res["verdict"] == "BLOCKED":
        sys.exit(1)


if __name__ == "__main__":
    main()
