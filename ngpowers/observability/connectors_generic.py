#!/usr/bin/env python3
"""Universal & local observability connectors: declarative http_json, custom_pipe, files, commands, and internal state."""

from __future__ import annotations

import csv
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import Counter
from typing import Any, Dict, List, Mapping

from ngpowers.core.config import ensure_within_root, load_config
from ngpowers.core.execution_backend import get_execution_backend
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.observability.models import (
    ConnectorContext,
    ConnectorResult,
    RE_ERROR_LINE,
    VALID_SEVERITIES,
    evaluate_threshold,
    extract_dot_path,
    finalize_query_status,
    infer_category_from_name,
    make_signal,
    make_status,
    normalize_log_line,
    parse_threshold_rule,
    render_query_template,
    safe_float,
)
from ngpowers.observability.transport import request_json

_RE_GH_ISSUE_LIST = re.compile(r"^gh\s+issue\s+list\b", re.IGNORECASE)
_RE_SHELL_META = re.compile(r"[;&|`$><\r\n]")


def _split_argv_safe(raw_cmd: Any) -> List[str]:
    if isinstance(raw_cmd, list):
        return [str(tok) for tok in raw_cmd if str(tok)]
    text = str(raw_cmd or "").strip()
    if not text or _RE_SHELL_META.search(text):
        return []
    try:
        tokens = shlex.split(text, posix=(os.name != "nt"))
    except ValueError:
        return []
    out: List[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            tok = tok[1:-1]
        if tok:
            out.append(tok)
    return out


def query_http_json(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """Declarative read-only REST JSON connector supporting arbitrary internal/vendor HTTP APIs."""
    endpoints = cfg.get("endpoints") if isinstance(cfg, Mapping) else None
    if isinstance(cfg, Mapping) and not cfg.get("enabled", True):
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    items_cfg: Dict[str, Mapping[str, Any]] = {}
    if isinstance(endpoints, Mapping):
        for name, entry in endpoints.items():
            if isinstance(entry, Mapping):
                items_cfg[str(name)] = entry
    elif isinstance(endpoints, list):
        for idx, entry in enumerate(endpoints):
            if isinstance(entry, Mapping):
                items_cfg[str(entry.get("name") or f"endpoint_{idx}")] = entry

    if not items_cfg:
        return ConnectorResult(status=make_status("skipped", reason="no endpoints configured"))

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    for name, ep in items_cfg.items():
        if not ep.get("enabled", True):
            continue
        url = render_query_template(str(ep.get("url") or "").strip(), ctx)
        if not url:
            errors.append(f"{name}: missing url")
            error_codes.append("connector_config_invalid")
            continue
        method = str(ep.get("method") or "GET").strip().upper()
        if method not in ("GET", "POST"):
            errors.append(f"{name}: method {method} blocked (read-only GET/POST only)")
            error_codes.append("connector_config_invalid")
            continue
        json_body = ep.get("body") if method == "POST" else None
        data, err, meta = request_json(
            url,
            method=method,
            json_body=json_body,
            cfg=ep,
            net_cfg=ctx.net_cfg,
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            errors.append(f"{name}: {err}")
            error_codes.append(str(meta.get("error_code") or ""))
            continue

        items_path = str(ep.get("items_path") or "").strip()
        target = extract_dot_path(data, items_path) if items_path else data
        entries = target if isinstance(target, list) else ([target] if target is not None else [])
        summary_field = str(ep.get("summary_field") or "summary").strip()
        value_field = str(ep.get("value_field") or "value").strip()
        sev_field = str(ep.get("severity_field") or "severity").strip()
        default_cat = str(ep.get("category") or infer_category_from_name(name, default="quality")).strip().lower()
        threshold = parse_threshold_rule(ep)

        for idx, entry in enumerate(entries[:20]):
            if isinstance(entry, Mapping):
                val = extract_dot_path(entry, value_field)
                summ = extract_dot_path(entry, summary_field) or f"{name}={val}"
                raw_sev = str(extract_dot_path(entry, sev_field) or "").lower()
            else:
                val = entry
                summ = f"{name}={entry}"
                raw_sev = ""
            num_val = safe_float(val)
            base_sev = raw_sev if raw_sev in VALID_SEVERITIES else str(ep.get("severity") or "medium").lower()
            sev = evaluate_threshold(num_val, threshold, default=base_sev if base_sev in VALID_SEVERITIES else "medium")
            signals.append(
                make_signal(
                    source_type="http_json",
                    service_id=ctx.service_id,
                    category=default_cat,
                    severity=sev,
                    metric_name=f"{name}" if len(entries) == 1 else f"{name}:{idx}",
                    metric_value="" if val is None else str(val),
                    summary=f"HTTP [{name}]: {summ}",
                    evidence_ref=f"http_json://{name}",
                    guard=ctx.guard,
                )
            )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def query_custom_pipes(cfg: Any, ctx: ConnectorContext) -> ConnectorResult:
    """Universal shell-free NDJSON pipe connector for arbitrary user read-only scripts/CLIs."""
    pipes: Dict[str, Any] = {}
    if isinstance(cfg, Mapping):
        if "enabled" in cfg and not cfg.get("enabled"):
            return ConnectorResult(status=make_status("skipped", reason="not configured"))
        raw_pipes = cfg.get("pipes") if isinstance(cfg.get("pipes"), Mapping) else cfg
        for k, v in raw_pipes.items():
            if k in ("enabled", "allow_external_binaries"):
                continue
            pipes[str(k)] = v
    elif isinstance(cfg, list):
        for idx, item in enumerate(cfg):
            if isinstance(item, Mapping):
                pipes[str(item.get("name") or f"pipe_{idx}")] = item

    if not pipes:
        return ConnectorResult(status=make_status("skipped", reason="no custom pipes configured"))

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    gov_fail_mode = str((load_config(ctx.project_root).get("governance") or {}).get("fail_mode") or "closed").strip().lower()
    allow_external = bool(cfg.get("allow_external_binaries", False)) if isinstance(cfg, Mapping) else False
    interpreter_names = {"python", "python3", "py", "node", "bash", "sh"}

    for name, spec in pipes.items():
        raw_cmd = spec.get("cmd") if isinstance(spec, Mapping) else spec
        argv = _split_argv_safe(raw_cmd)
        if not argv:
            errors.append(f"{name}: invalid or unsafe pipe command")
            error_codes.append("connector_config_invalid")
            continue
        argv = [render_query_template(tok, ctx) for tok in argv]
        if gov_fail_mode == "closed" and not allow_external:
            inline_exec_flags = frozenset({"-c", "-e", "--eval", "-m", "-command", "-encodedcommand", "-enc"})
            exe_base = os.path.basename(argv[0]).lower()
            exe_stem = exe_base[:-4] if exe_base.endswith(".exe") else exe_base
            is_interp = exe_stem in interpreter_names or os.path.normcase(os.path.abspath(argv[0])) == os.path.normcase(os.path.abspath(sys.executable))
            confined_ok = True
            if not is_interp:
                # Bare PATH binaries (e.g. curl, cmd, powershell) are blocked unless allow_external_binaries=true
                try:
                    resolved_bin = ensure_within_root(ctx.project_root, argv[0], label="custom_pipe_binary")
                    if not os.path.isfile(resolved_bin):
                        confined_ok = False
                except ValueError:
                    confined_ok = False
            else:
                has_confined_script = False
                for tok in argv[1:]:
                    tok_low = tok.strip().lower()
                    if tok_low.split("=", 1)[0] in inline_exec_flags:
                        confined_ok = False
                        break
                    if tok.startswith("-"):
                        continue
                    if ".." in tok.replace("\\", "/").split("/"):
                        confined_ok = False
                        break
                    if tok.endswith((".py", ".js", ".mjs", ".sh", ".ps1")):
                        try:
                            ensure_within_root(ctx.project_root, tok, label="custom_pipe_script")
                            has_confined_script = True
                        except ValueError:
                            confined_ok = False
                            break
                if not has_confined_script:
                    confined_ok = False
            if not confined_ok:
                errors.append(f"{name}: blocked unsafe or external command (set custom_pipes.allow_external_binaries: true to override)")
                error_codes.append("connector_config_invalid")
                continue
        env = os.environ.copy()
        env["NGP_OBSERVE_SERVICE"] = ctx.service_id or ""
        env["NGP_OBSERVE_SINCE"] = ctx.since_str or "24h"
        try:
            proc = subprocess.run(
                argv,
                cwd=ctx.project_root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(1, ctx.timeout),
                shell=False,
            )
        except subprocess.TimeoutExpired:
            errors.append(f"{name}: timed out")
            error_codes.append("connector_timeout")
            continue
        except OSError as exc:
            errors.append(f"{name}: {exc}")
            error_codes.append("connector_unreachable")
            continue

        raw_bytes += len((proc.stdout or "").encode("utf-8", errors="ignore"))
        if proc.returncode != 0:
            errors.append(f"{name}: exited {proc.returncode}")
            error_codes.append("connector_query_failed")
            continue

        for line in (proc.stdout or "").splitlines()[:50]:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, Mapping):
                continue
            summ = str(obj.get("summary") or obj.get("message") or "").strip()
            if not summ:
                continue
            signals.append(
                make_signal(
                    source_type="custom_pipe",
                    service_id=str(obj.get("service_id") or ctx.service_id),
                    category=str(obj.get("category") or infer_category_from_name(name, default="quality")),
                    severity=str(obj.get("severity") or "medium"),
                    metric_name=str(obj.get("metric_name") or f"pipe:{name}"),
                    metric_value=str(obj.get("metric_value") or obj.get("value") or ""),
                    summary=summ,
                    evidence_ref=str(obj.get("evidence_ref") or f"pipe://{name}"),
                    guard=ctx.guard,
                )
            )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def collect_local_signal_files(ctx: ConnectorContext) -> ConnectorResult:
    """Scan local signal dumps (`docs/signals/*.csv|jsonl|json|md|log`) and optional `--log-file`."""
    signals: List[Dict[str, Any]] = []
    scanned_files: List[str] = []
    raw_bytes = 0

    rel_dir = str(ctx.obs_cfg.get("signals_dir") or "docs/signals")
    candidates: List[str] = []
    try:
        sig_dir = ensure_within_root(ctx.project_root, rel_dir, label="signals_dir")
        if os.path.isdir(sig_dir):
            for fn in sorted(os.listdir(sig_dir)):
                fp = os.path.join(sig_dir, fn)
                if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in (".csv", ".jsonl", ".json", ".md", ".log"):
                    candidates.append(fp)
    except ValueError:
        pass

    if ctx.log_file:
        try:
            abs_log = ctx.log_file if os.path.isabs(ctx.log_file) else os.path.join(ctx.project_root, ctx.log_file)
            if os.path.isfile(abs_log):
                candidates.append(abs_log)
        except OSError:
            pass

    for fp in candidates[:30]:
        abs_fp = os.path.abspath(fp)
        abs_root = os.path.abspath(ctx.project_root)
        rel_ref = os.path.relpath(abs_fp, abs_root).replace("\\", "/") if abs_fp.startswith(abs_root) else fp
        ext = os.path.splitext(fp)[1].lower()
        scanned_files.append(rel_ref)
        try:
            raw_bytes += os.path.getsize(fp)
            if ext == ".csv":
                with open(fp, "r", encoding="utf-8", errors="replace", newline="") as f:
                    for idx, row in enumerate(csv.DictReader(f), start=2):
                        if idx > 60:
                            break
                        row_svc = (row.get("service_id") or row.get("service") or ctx.service_id or "").strip()
                        if ctx.service_id and row_svc and row_svc != ctx.service_id:
                            continue
                        summary = (row.get("summary") or row.get("title") or row.get("feedback") or row.get("message") or "").strip()
                        if not summary:
                            continue
                        signals.append(
                            make_signal(
                                source_type="feedback_file",
                                service_id=row_svc or ctx.service_id,
                                category=(row.get("category") or infer_category_from_name(summary, "value")),
                                severity=(row.get("severity") or "medium"),
                                metric_name=(row.get("metric_name") or row.get("metric") or ""),
                                metric_value=(row.get("metric_value") or row.get("value") or ""),
                                summary=summary,
                                evidence_ref=f"{rel_ref}#L{idx}",
                                guard=ctx.guard,
                            )
                        )
            elif ext in (".jsonl", ".json"):
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    raw_text = f.read().strip()
                items: List[Any] = []
                if ext == ".jsonl":
                    for ln in raw_text.splitlines()[:60]:
                        if ln.strip():
                            try:
                                items.append(json.loads(ln))
                            except json.JSONDecodeError:
                                pass
                else:
                    parsed = json.loads(raw_text) if raw_text else []
                    items = parsed if isinstance(parsed, list) else [parsed]
                for idx, obj in enumerate(items[:60], start=1):
                    if not isinstance(obj, dict):
                        continue
                    row_svc = str(obj.get("service_id") or obj.get("service") or ctx.service_id or "").strip()
                    if ctx.service_id and row_svc and row_svc != ctx.service_id:
                        continue
                    summary = str(obj.get("summary") or obj.get("title") or obj.get("message") or obj.get("feedback") or "").strip()
                    if not summary:
                        continue
                    signals.append(
                        make_signal(
                            source_type="feedback_file",
                            service_id=row_svc or ctx.service_id,
                            category=str(obj.get("category") or infer_category_from_name(summary, "value")),
                            severity=str(obj.get("severity") or "medium"),
                            metric_name=str(obj.get("metric_name") or obj.get("metric") or ""),
                            metric_value=str(obj.get("metric_value") or obj.get("value") or ""),
                            summary=summary,
                            evidence_ref=f"{rel_ref}#{idx}",
                            guard=ctx.guard,
                        )
                    )
            elif ext == ".md":
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    for idx, raw_ln in enumerate(f, start=1):
                        if idx > 120:
                            break
                        stripped = raw_ln.strip()
                        if stripped.startswith(("- ", "* ")) and len(stripped) > 12:
                            text = stripped[2:].strip()
                            signals.append(
                                make_signal(
                                    source_type="feedback_file",
                                    service_id=ctx.service_id,
                                    category=infer_category_from_name(text, "value"),
                                    severity="medium",
                                    summary=text,
                                    evidence_ref=f"{rel_ref}#L{idx}",
                                    guard=ctx.guard,
                                )
                            )
            elif ext == ".log":
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    err_lines = [ln for ln in f.read().splitlines() if RE_ERROR_LINE.search(ln)]
                if err_lines:
                    for sig_txt, cnt in Counter(normalize_log_line(ln) for ln in err_lines).most_common(5):
                        signals.append(
                            make_signal(
                                source_type="log_file",
                                service_id=ctx.service_id,
                                category="reliability",
                                severity="high" if cnt >= 3 else "medium",
                                metric_name="log_error_signature",
                                metric_value=str(cnt),
                                summary=f"Log error ({cnt}x): {sig_txt}",
                                evidence_ref=rel_ref,
                                guard=ctx.guard,
                            )
                        )
        except (OSError, json.JSONDecodeError, csv.Error):
            continue

    status = make_status(
        "ok" if scanned_files else "skipped",
        signal_count=len(signals),
        extra={"files_scanned": scanned_files} if scanned_files else None,
    )
    return ConnectorResult(signals=signals, status=status, raw_bytes=raw_bytes)


def collect_local_commands(ctx: ConnectorContext) -> ConnectorResult:
    """Execute configured read-only diagnostic commands strictly shell-free (`shell=False`)."""
    from ngpowers.ops.ops_triage import _read_local_file_native, validate_readonly_command

    cmds: Dict[str, Any] = {}
    pslc_conn = ctx.pslc_cfg.get("context_connectors") or {}
    for src in (pslc_conn.get("local_commands"), ctx.obs_cfg.get("local_commands")):
        if isinstance(src, dict):
            cmds.update(src)

    if not cmds:
        return ConnectorResult(status=make_status("skipped", reason="no local_commands configured"))

    allowed_log_dirs = pslc_conn.get("allowed_log_dirs") or []
    target_keys = [ctx.connector_name] if ctx.connector_name and ctx.connector_name in cmds else list(cmds.keys())[:5]
    backend = get_execution_backend(ctx.project_root)
    signals: List[Dict[str, Any]] = []
    blocked: List[str] = []
    raw_bytes = 0

    for key in target_keys:
        raw_cmd = render_query_template(str(cmds[key]), ctx).strip()
        if _RE_GH_ISSUE_LIST.match(raw_cmd) and not _RE_SHELL_META.search(raw_cmd):
            argv = _split_argv_safe(raw_cmd)
            is_ok = bool(argv)
        else:
            is_ok, argv, _reason = validate_readonly_command(
                raw_cmd,
                project_root=ctx.project_root,
                allowed_log_dirs=allowed_log_dirs if isinstance(allowed_log_dirs, list) else [],
            )
        if not is_ok:
            blocked.append(key)
            continue
        if argv and argv[0] in ("cat", "tail") and shutil.which(argv[0]) is None:
            raw_out = _read_local_file_native(argv, ctx.project_root)
        else:
            res = backend.execute(argv, cwd=ctx.project_root, timeout=max(1, ctx.timeout), shell=False)
            raw_out = str(res.get("stdout", "")) + "\n" + str(res.get("stderr", ""))
        raw_bytes += len(raw_out.encode("utf-8", errors="ignore"))
        out = ctx.guard.redact_text(raw_out)
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if not lines:
            continue
        err_lines = [ln for ln in lines if RE_ERROR_LINE.search(ln)]
        sample = (err_lines or lines)[0][:180]
        signals.append(
            make_signal(
                source_type="local_command",
                service_id=ctx.service_id,
                category="reliability" if err_lines else infer_category_from_name(key, "quality"),
                severity="high" if len(err_lines) >= 3 else "medium",
                metric_name=f"cmd:{key}",
                metric_value=str(len(err_lines) if err_lines else len(lines)),
                summary=f"Command [{key}] ({len(lines)} lines, {len(err_lines)} errors): {sample}",
                evidence_ref=f"cmd://{key}",
                guard=ctx.guard,
            )
        )

    return ConnectorResult(
        signals=signals,
        status=make_status("ok", signal_count=len(signals), extra={"blocked": blocked}),
        raw_bytes=raw_bytes,
    )


def collect_internal_ngpowers_signals(ctx: ConnectorContext) -> ConnectorResult:
    """Collect internal NGPowers signals from `state.db` (PSLC feedback, problems, defects, vulns, SLO) and As-Is specs."""
    resolved_db = resolve_db_path(ctx.db_path, project_root=ctx.project_root)
    signals: List[Dict[str, Any]] = []
    specs_found: List[str] = []
    services_found: List[str] = []

    for candidate in ("SYSTEM_MAP.md", "service_spec.md", "frontend_spec.md", "docs/product/product_context.md"):
        if os.path.isfile(os.path.join(ctx.project_root, candidate)):
            specs_found.append(candidate)

    services_dir = os.path.join(ctx.project_root, "services")
    if os.path.isdir(services_dir):
        for entry in sorted(os.listdir(services_dir)):
            spec_p = os.path.join(services_dir, entry, "service_spec.md")
            if os.path.isfile(spec_p):
                specs_found.append(f"services/{entry}/service_spec.md")
                services_found.append(entry)

    if os.path.isfile(resolved_db):
        db = StateDB(resolved_db)

        if ctx.service_id:
            fb_rows = db.run_query(
                "SELECT event_id, incident_id, service_id, category, summary, generated_delta_path "
                "FROM ops_feedback_events WHERE status = 'open' AND service_id = ? ORDER BY created_at DESC LIMIT 20;",
                (ctx.service_id,),
                fetch_all=True,
            ) or []
        else:
            fb_rows = db.run_query(
                "SELECT event_id, incident_id, service_id, category, summary, generated_delta_path "
                "FROM ops_feedback_events WHERE status = 'open' ORDER BY created_at DESC LIMIT 20;",
                fetch_all=True,
            ) or []
        for eid, inc_id, svc, cat, summ, delta_p in fb_rows:
            signals.append(
                make_signal(
                    source_type="pslc_ops",
                    service_id=svc,
                    category="reliability",
                    severity="high",
                    metric_name=f"ops_feedback:{cat}",
                    metric_value=inc_id or eid,
                    summary=f"PSLC feedback [{inc_id or eid}] on {svc}: {summ or cat}",
                    evidence_ref=delta_p or f"ops_feedback:{eid}",
                    guard=ctx.guard,
                )
            )

        if ctx.service_id:
            prob_rows = db.run_query(
                "SELECT problem_id, service_id, title, recurrence_count FROM problems "
                "WHERE status != 'resolved' AND service_id = ? ORDER BY recurrence_count DESC LIMIT 10;",
                (ctx.service_id,),
                fetch_all=True,
            ) or []
        else:
            prob_rows = db.run_query(
                "SELECT problem_id, service_id, title, recurrence_count FROM problems "
                "WHERE status != 'resolved' ORDER BY recurrence_count DESC LIMIT 10;",
                fetch_all=True,
            ) or []
        for pid, svc, title, rec_cnt in prob_rows:
            signals.append(
                make_signal(
                    source_type="pslc_ops",
                    service_id=svc,
                    category="reliability",
                    severity="critical" if int(rec_cnt or 1) >= 3 else "high",
                    metric_name="chronic_problem_recurrence",
                    metric_value=str(rec_cnt or 1),
                    summary=f"Chronic PSLC problem [{pid}] ({rec_cnt}x) on {svc}: {title}",
                    evidence_ref=f"problem:{pid}",
                    guard=ctx.guard,
                )
            )

        def_rows = db.run_query(
            "SELECT task_id, file_path, description FROM defects WHERE status = 'open' ORDER BY created_at DESC LIMIT 15;",
            fetch_all=True,
        ) or []
        for tid, fp, desc in def_rows:
            signals.append(
                make_signal(
                    source_type="pdlc_quality",
                    service_id=ctx.service_id,
                    category="quality",
                    severity="high",
                    metric_name="open_qa_defect",
                    metric_value=str(tid or ""),
                    summary=f"Open QA defect ({tid}): {desc}",
                    evidence_ref=fp or f"task:{tid}",
                    guard=ctx.guard,
                )
            )

        vuln_rows = db.run_query(
            "SELECT task_id, severity, file_path, description FROM vulnerabilities WHERE status = 'open' ORDER BY created_at DESC LIMIT 15;",
            fetch_all=True,
        ) or []
        for tid, sev, fp, desc in vuln_rows:
            signals.append(
                make_signal(
                    source_type="pdlc_quality",
                    service_id=ctx.service_id,
                    category="quality",
                    severity=str(sev or "high").lower(),
                    metric_name="open_security_vulnerability",
                    metric_value=str(tid or ""),
                    summary=f"Open Security finding [{sev}] ({tid}): {desc}",
                    evidence_ref=fp or f"task:{tid}",
                    guard=ctx.guard,
                )
            )

        svc_rows = db.run_query(
            "SELECT service_id, lifecycle_stage, orr_status FROM service_catalog WHERE lifecycle_stage != 'decommissioned';",
            fetch_all=True,
        ) or []
        for svc_id, _stage, _orr_st in svc_rows:
            if svc_id not in services_found:
                services_found.append(svc_id)
            if ctx.service_id and svc_id != ctx.service_id:
                continue
            try:
                from ngpowers.ops.service_lifecycle import get_slo_status

                slo = get_slo_status(svc_id, project_root=ctx.project_root, db_path=resolved_db)
                burn_pct = float(slo.get("burn_pct", 0.0) or 0.0)
                if burn_pct >= 50.0 or slo.get("freeze_recommended"):
                    signals.append(
                        make_signal(
                            source_type="pslc_ops",
                            service_id=svc_id,
                            category="reliability",
                            severity="critical" if slo.get("freeze_recommended") else "high",
                            metric_name="slo_error_budget_burn_pct",
                            metric_value=str(burn_pct),
                            summary=f"SLO Error Budget burn on {svc_id}: {burn_pct}% (freeze={slo.get('freeze_recommended')})",
                            evidence_ref=f"slo:{svc_id}",
                            guard=ctx.guard,
                        )
                    )
            except Exception:
                pass

    inventory = {"specs": sorted(set(specs_found)), "services": sorted(set(services_found))}
    raw_bytes = sum(len(s.get("summary", "").encode("utf-8")) for s in signals)
    return ConnectorResult(
        signals=signals,
        status=make_status("ok", signal_count=len(signals)),
        raw_bytes=raw_bytes,
        inventory=inventory,
    )
