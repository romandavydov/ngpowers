#!/usr/bin/env python3
"""HTML feature report and interactive SDLC dashboard rendering mixin for StateDB."""

from __future__ import annotations

import html as html_lib
import json
import os
import re
import sqlite3
import sys
from typing import Any, Dict, List


def _esc(val: Any) -> str:
    return html_lib.escape(str(val if val is not None else ""), quote=True)


def _safe_script_json(serialized: str) -> str:
    return serialized.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _safe_filename_token(raw: Any) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(raw or "unknown")).strip("._")
    return cleaned or "unknown"


_I18N: Dict[str, Dict[str, str]] = {
    "en": {
        "task_info": "Task Details",
        "current_phase": "Current SDLC Phase:",
        "task_status": "Task Status:",
        "artifacts": "Artifacts:",
        "handoff_timeline": "Handoff Timeline",
        "ciso_heading": "CISO Security Gate",
        "qa_heading": "QA Defects Gate",
        "lbl_open": "Open",
        "lbl_mitigated": "Mitigated",
        "lbl_fp": "False Positive",
        "lbl_fixed": "Fixed",
        "lbl_completed": "Completed",
        "lbl_active": "Active",
        "lbl_planned": "Planned",
        "lbl_details": "Details",
        "incomplete_gate_warning": (
            "Warning: Task is at Phase {phase} (status: {status}). "
            "gate_verdict PASSED reflects open DB defects and vulnerabilities only — "
            "it is not a substitute for ngpowers validate-verify."
        ),
        "metrics_warning_prefix": "Warning: Live metrics could not be computed — showing N/A placeholders:",
        "total_tasks": "Total SDLC Tasks",
        "planned_suffix": "planned",
        "completed_tasks": "Completed Tasks",
        "qa_defects": "QA Defects (Open / Resolved)",
        "ciso_vulns": "CISO Vulnerabilities (Open / Mitigated)",
        "handoffs": "Handoffs",
        "card_dora_lt_mttr": "DORA Lead Time / MTTR",
        "card_dora_df_cfr": "Deploy Freq / CFR",
        "card_dora_rework_fdrt": "Rework Rate / Failed Deploy Recovery",
        "card_sdd_spof": "SDD Coverage / SPOF",
        "search_placeholder": "Search by task ID or branch...",
        "all_phases": "All phases (Phase 0-4)",
        "all_statuses": "All statuses",
        "status_active": "Active",
        "status_completed": "Completed",
        "status_planned": "Planned",
        "tasks_heading": "SDLC Task Registry (Click for details)",
        "col_phase": "Current Phase",
        "col_status": "Status",
        "col_defects": "QA Defects",
        "col_vulns": "CISO Vulnerabilities",
        "col_actions": "Actions",
        "hotspot_heading": "Hotspot File Radar",
        "col_file": "Codebase File",
        "col_issues": "Total QA & CISO Findings",
        "modal_title": "Task Details",
        "issues_unit": "vulns/defects",
        "tab_timeline": "Handoff Timeline",
        "tab_ciso": "CISO Security",
        "tab_qa": "QA Defects",
        "tab_artifacts": "Artifacts",
        "modal_timeline_h": "Agent Handoff Timeline",
        "modal_timeline_empty": "No handoffs recorded.",
        "modal_ciso_h": "CISO Security Vulnerabilities",
        "modal_ciso_empty": "No vulnerabilities detected.",
        "modal_qa_h": "QA Defects Registry",
        "modal_qa_empty": "No defects found.",
        "modal_art_h": "Task Artifacts",
        "modal_art_dir": "Artifact directory:",
    },
    "ru": {
        "task_info": "Сведения о задаче",
        "current_phase": "Текущая Фаза SDLC:",
        "task_status": "Статус задачи:",
        "artifacts": "Артефакты:",
        "handoff_timeline": "Handoff Timeline (Передача ответственности)",
        "ciso_heading": "CISO Security Gate",
        "qa_heading": "Реестр дефектов QA",
        "lbl_open": "Открыто",
        "lbl_mitigated": "Смягчено",
        "lbl_fp": "Ложнополож.",
        "lbl_fixed": "Исправлено",
        "lbl_completed": "Завершено",
        "lbl_active": "В работе",
        "lbl_planned": "Запланировано",
        "lbl_details": "Детали",
        "incomplete_gate_warning": (
            "Внимание: задача находится на Phase {phase} (статус: {status}). "
            "gate_verdict PASSED отражает только отсутствие открытых дефектов и уязвимостей в БД "
            "и не заменяет ngpowers validate-verify."
        ),
        "metrics_warning_prefix": "Внимание: не удалось рассчитать метрики — показаны значения N/A:",
        "total_tasks": "Всего задач SDLC",
        "planned_suffix": "в плане",
        "completed_tasks": "Завершено задач",
        "qa_defects": "Дефекты QA (Открытые / Закрытые)",
        "ciso_vulns": "CISO Уязвимости (Открытые / Смягченные)",
        "handoffs": "Передачи Handoffs",
        "card_dora_lt_mttr": "DORA Lead Time / MTTR",
        "card_dora_df_cfr": "Частота деплоев / CFR",
        "card_dora_rework_fdrt": "Rework Rate / Восст. после сбоя",
        "card_sdd_spof": "Покрытие SDD / SPOF",
        "search_placeholder": "Поиск по ID задачи или ветке...",
        "all_phases": "Все фазы (Phase 0-4)",
        "all_statuses": "Все статусы",
        "status_active": "В работе",
        "status_completed": "Завершено",
        "status_planned": "Запланировано",
        "tasks_heading": "Реестр задач SDLC (Кликните для деталей)",
        "col_phase": "Текущая Фаза",
        "col_status": "Статус",
        "col_defects": "Дефекты QA",
        "col_vulns": "CISO Уязвимости",
        "col_actions": "Действия",
        "hotspot_heading": "Hotspot File Radar (Проблемные файлы кодовой базы)",
        "col_file": "Файл кодовой базы",
        "col_issues": "Всего находок QA & CISO",
        "modal_title": "Детали задачи",
        "issues_unit": "уязвимостей/багов",
        "tab_timeline": "Передачи (Handoff)",
        "tab_ciso": "Безопасность CISO",
        "tab_qa": "Дефекты QA",
        "tab_artifacts": "Артефакты",
        "modal_timeline_h": "Лента передачи контекста между ИИ-агентами (Handoff Timeline)",
        "modal_timeline_empty": "Передачи контекста не зафиксированы.",
        "modal_ciso_h": "Статус CISO Уязвимостей Безопасности",
        "modal_ciso_empty": "Уязвимостей не обнаружено.",
        "modal_qa_h": "Реестр дефектов QA",
        "modal_qa_empty": "Дефектов не найдено.",
        "modal_art_h": "Артефакты задачи",
        "modal_art_dir": "Директория артефактов:",
    },
}


class StateDBReportsMixin:
    """Mixin providing standalone offline HTML report exporters for StateDB."""

    def _resolve_report_lang(self, lang: str | None = None) -> str:
        if lang:
            return "ru" if str(lang).lower().startswith("ru") else "en"
        try:
            from ngpowers.core.config import resolve_project_language, resolve_project_root_from_db
            proj_root = resolve_project_root_from_db(db_path=self.db_path)
            return "ru" if resolve_project_language(proj_root) == "ru" else "en"
        except Exception:
            return "en"

    def export_feature_html_report(
        self,
        task_id: str,
        output_path: str | None = None,
        lang: str | None = None,
    ) -> Dict[str, Any]:
        """Generate focused offline Single-Feature HTML Report (sdlc_report_<task_id>.html)."""
        eff_lang = self._resolve_report_lang(lang)
        t = _I18N[eff_lang]
        rep = self.get_feature_report(task_id)
        if rep.get("status") == "error":
            return rep

        f = rep["feature_report"]

        if not output_path:
            db_dir = os.path.dirname(os.path.abspath(self.db_path))
            reports_dir = os.path.abspath(os.path.join(db_dir, "reports"))
            safe_token = _safe_filename_token(task_id)
            candidate = os.path.abspath(os.path.join(reports_dir, f"sdlc_report_{safe_token}.html"))
            if os.path.commonpath([reports_dir, candidate]) != reports_dir:
                raise ValueError(f"Unsafe report output path derived for task_id '{task_id}'")
            output_path = candidate

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

        verdict_color = "#4ade80" if f["gate_verdict"] == "PASSED" else "#f87171"
        e_task = _esc(task_id)
        e_verdict = _esc(f["gate_verdict"])
        e_fid = _esc(f["task_id"])
        e_branch = _esc(f["branch_name"])
        e_phase = _esc(f["current_phase"])
        e_status = _esc(f.get("task_status", ""))
        e_art = _esc(f["artifact_dir"])

        warning_html = ""
        if f["gate_verdict"] == "PASSED" and not f.get("is_phase_verified", False):
            warn_msg = t["incomplete_gate_warning"].format(
                phase=f["current_phase"],
                status=f.get("task_status") or "unknown",
            )
            warning_html = f'<div class="warning-banner">{_esc(warn_msg)}</div>'

        ciso_open = int(f["ciso_vulnerabilities"]["open_count"])
        ciso_mit = int(f["ciso_vulnerabilities"]["mitigated_count"])
        ciso_fp = int(f["ciso_vulnerabilities"].get("false_positive_count", 0))

        html_content = f"""<!DOCTYPE html>
<html lang="{eff_lang}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>NGPowers Single Feature Report: {e_task}</title>
    <style>
        body {{
            font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            background-color: #0f172a;
            color: #f8fafc;
            margin: 0;
            padding: 24px;
        }}
        .card {{
            background: #1e293b;
            border-radius: 12px;
            padding: 20px;
            margin-bottom: 20px;
            border: 1px solid #334155;
        }}
        .verdict-banner {{
            padding: 16px 24px;
            border-radius: 8px;
            font-size: 24px;
            font-weight: bold;
            text-align: center;
            background: {verdict_color}22;
            color: {verdict_color};
            border: 2px solid {verdict_color};
            margin-bottom: 16px;
        }}
        .warning-banner {{
            padding: 12px 16px;
            border-radius: 8px;
            background: #fbbf2422;
            color: #fde68a;
            border: 1px solid #fbbf24;
            margin-bottom: 20px;
            font-size: 14px;
        }}
        code {{ background: #0f172a; padding: 2px 6px; border-radius: 4px; color: #38bdf8; }}
        table {{ width: 100%; border-collapse: collapse; margin-top: 12px; }}
        th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid #334155; }}
        th {{ background: #0f172a; color: #94a3b8; }}
    </style>
</head>
<body>
    <h1>NGPowers Feature Pipeline Report: {e_task}</h1>

    <div class="verdict-banner">
        GATE VERDICT: {e_verdict}
    </div>
    {warning_html}

    <div class="card">
        <h3>{_esc(t['task_info'])}</h3>
        <p><strong>Feature ID:</strong> {e_fid}</p>
        <p><strong>Git Branch:</strong> <code>{e_branch}</code></p>
        <p><strong>{_esc(t['current_phase'])}</strong> Phase {e_phase}</p>
        <p><strong>{_esc(t['task_status'])}</strong> <code>{e_status or 'N/A'}</code></p>
        <p><strong>{_esc(t['artifacts'])}</strong> <code>{e_art}</code></p>
    </div>

    <div class="card">
        <h3>{_esc(t['ciso_heading'])} ({ciso_open} {_esc(t['lbl_open'])} / {ciso_mit} {_esc(t['lbl_mitigated'])} / {ciso_fp} {_esc(t['lbl_fp'])})</h3>
        <table>
            <thead><tr><th>Severity</th><th>File</th><th>Description</th><th>Status</th></tr></thead>
            <tbody>
"""
        for v in f["ciso_vulnerabilities"]["details"]:
            sev_color = "#f87171" if v["severity"] in ("high", "critical") else "#fbbf24"
            html_content += f"""<tr>
                <td><span style="color:{sev_color}; font-weight:bold;">{_esc(str(v['severity']).upper())}</span></td>
                <td><code>{_esc(v['file_path'])}:{_esc(v['line_number'])}</code></td>
                <td>{_esc(v['description'])}</td>
                <td><b>{_esc(v['status'])}</b></td>
            </tr>"""

        html_content += f"""
            </tbody>
        </table>
    </div>

    <div class="card">
        <h3>{_esc(t['qa_heading'])}</h3>
        <table>
            <thead><tr><th>File</th><th>Description</th><th>Status</th></tr></thead>
            <tbody>
"""
        for d in f["qa_defects"]["details"]:
            html_content += f"""<tr>
                <td><code>{_esc(d['file_path'])}:{_esc(d['line_number'])}</code></td>
                <td>{_esc(d['description'])}</td>
                <td><b>{_esc(d['status'])}</b></td>
            </tr>"""

        html_content += f"""
            </tbody>
        </table>
    </div>

    <div class="card">
        <h3>{_esc(t['handoff_timeline'])}</h3>
        <ul>
"""
        for h in f["handoff_timeline"]:
            html_content += (
                f"<li><b>{_esc(h['timestamp'])}</b>: <code>{_esc(h['sender'])}</code>"
                f" &rarr; <code>{_esc(h['recipient'])}</code> (Action: <i>{_esc(h['action'])}</i>)</li>"
            )

        html_content += """
        </ul>
    </div>
</body>
</html>
"""
        with open(output_path, "w", encoding="utf-8") as file:
            file.write(html_content)

        return {"status": "success", "message": f"Single Feature HTML report exported to: {output_path}", "output_path": output_path}

    def export_html_dashboard(
        self,
        output_path: str | None = None,
        lang: str | None = None,
    ) -> Dict[str, Any]:
        """Generate offline self-contained interactive SDLC Analytics Dashboard with Drill-Down Explorer."""
        from ngpowers.core.config import resolve_project_root_from_db
        from ngpowers.core.state_db import PLANNING_TASK_STATUSES

        eff_lang = self._resolve_report_lang(lang)
        t = _I18N[eff_lang]
        stats = self.get_analytics_stats()["sdlc_analytics"]

        # Batch-load tasks and related rows in constant query count (no N+1).
        raw_tasks = self.run_query("""
            SELECT t.task_id, t.branch_name, t.current_phase, t.status, t.updated_at,
                   (SELECT COUNT(*) FROM defects d WHERE d.task_id = t.task_id AND d.status = 'open') as open_def,
                   (SELECT COUNT(*) FROM defects d WHERE d.task_id = t.task_id AND d.status = 'resolved') as res_def,
                   (SELECT COUNT(*) FROM vulnerabilities v WHERE v.task_id = t.task_id AND v.status = 'open') as open_vuln,
                   (SELECT COUNT(*) FROM vulnerabilities v WHERE v.task_id = t.task_id AND v.status = 'mitigated') as mit_vuln
            FROM tasks t ORDER BY t.updated_at DESC;
        """) or []

        defects_by_task: Dict[str, List[Dict[str, Any]]] = {}
        for r in self.run_query("SELECT task_id, id, file_path, line_number, description, status FROM defects;") or []:
            defects_by_task.setdefault(str(r[0]), []).append({
                "id": r[1],
                "file_path": r[2],
                "line_number": r[3],
                "description": r[4],
                "status": r[5],
            })

        vulns_by_task: Dict[str, List[Dict[str, Any]]] = {}
        for r in self.run_query("SELECT task_id, id, severity, file_path, line_number, description, status FROM vulnerabilities;") or []:
            vulns_by_task.setdefault(str(r[0]), []).append({
                "id": r[1],
                "severity": r[2],
                "file_path": r[3],
                "line_number": r[4],
                "description": r[5],
                "status": r[6],
            })

        handoffs_by_task: Dict[str, List[Dict[str, Any]]] = {}
        for r in self.run_query("SELECT task_id, id, sender, recipient, action, payload, timestamp FROM handoffs ORDER BY timestamp ASC;") or []:
            payload_obj: Dict[str, Any] = {}
            if r[5]:
                try:
                    loaded = json.loads(r[5])
                    payload_obj = loaded if isinstance(loaded, dict) else {"raw": loaded}
                except (json.JSONDecodeError, TypeError):
                    payload_obj = {}
            handoffs_by_task.setdefault(str(r[0]), []).append({
                "id": r[1],
                "sender": r[2],
                "recipient": r[3],
                "action": r[4],
                "payload": payload_obj,
                "timestamp": r[6],
            })

        art_by_task: Dict[str, str] = {}
        try:
            for r in self.run_query("SELECT task_id, artifact_dir FROM task_artifacts;") or []:
                if r[1]:
                    art_by_task[str(r[0])] = str(r[1])
        except sqlite3.Error:
            art_by_task = {}

        all_tasks_json: List[Dict[str, Any]] = []
        for r in raw_tasks:
            t_id = str(r[0])
            all_tasks_json.append({
                "task_id": t_id,
                "branch_name": r[1] or "",
                "current_phase": r[2],
                "status": r[3] or "active",
                "updated_at": r[4],
                "open_defects": r[5],
                "resolved_defects": r[6],
                "open_vulns": r[7],
                "mitigated_vulns": r[8],
                "defects_list": defects_by_task.get(t_id, []),
                "vulns_list": vulns_by_task.get(t_id, []),
                "handoffs_list": handoffs_by_task.get(t_id, []),
                "artifact_dir": art_by_task.get(t_id, "N/A"),
            })

        if not output_path:
            db_dir = os.path.dirname(os.path.abspath(self.db_path))
            output_path = os.path.join(db_dir, "reports", "sdlc_dashboard.html")

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

        tasks_data_serialized = _safe_script_json(json.dumps(all_tasks_json, ensure_ascii=False))
        hotspots_serialized = _safe_script_json(json.dumps(stats["hotspot_files"], ensure_ascii=False))
        planning_statuses_serialized = _safe_script_json(json.dumps(list(PLANNING_TASK_STATUSES), ensure_ascii=False))
        js_labels = {
            "lbl_completed": t["lbl_completed"],
            "lbl_active": t["lbl_active"],
            "lbl_planned": t["lbl_planned"],
            "lbl_open": t["lbl_open"],
            "lbl_fixed": t["lbl_fixed"],
            "lbl_mitigated": t["lbl_mitigated"],
            "lbl_details": t["lbl_details"],
            "issues_unit": t["issues_unit"],
            "modal_title": t["modal_title"],
            "modal_timeline_h": t["modal_timeline_h"],
            "modal_timeline_empty": t["modal_timeline_empty"],
            "modal_ciso_h": t["modal_ciso_h"],
            "modal_ciso_empty": t["modal_ciso_empty"],
            "modal_qa_h": t["modal_qa_h"],
            "modal_qa_empty": t["modal_qa_empty"],
            "modal_art_h": t["modal_art_h"],
            "modal_art_dir": t["modal_art_dir"],
        }
        js_labels_serialized = _safe_script_json(json.dumps(js_labels, ensure_ascii=False))

        dora_stats: Dict[str, Any] = {
            "lead_time_hours": 0.0,
            "deployment_frequency_per_week": 0.0,
            "change_failure_rate_pct": 0.0,
            "mttr_hours": 0.0,
            "deployment_rework_rate_pct": 0.0,
            "failed_deployment_recovery_time_hours": 0.0,
            "has_lead_time_data": False,
            "has_deployment_data": False,
            "has_incident_data": False,
            "has_failed_deploy_recovery_data": False,
        }
        sdd_stats: Dict[str, Any] = {"sdd_task_ratio_pct": 0.0, "has_task_data": False}
        spof_count: int | str = "N/A"
        metrics_warning = ""
        try:
            from ngpowers.ops.metrics_exporter import compute_metrics
            proj_dir = resolve_project_root_from_db(db_path=self.db_path)
            m_data = compute_metrics(project_root=proj_dir, db_path=self.db_path)
            dora_stats = m_data.get("dora", dora_stats)
            sdd_stats = m_data.get("sdd", sdd_stats)
            spof_count = m_data.get("competency", {}).get("spof_count", 0)
        except (ImportError, OSError, sqlite3.Error) as exc:
            metrics_warning = str(exc)
            print(f"Warning: Could not compute dashboard metrics: {exc}", file=sys.stderr)

        warning_banner_html = ""
        if metrics_warning:
            warning_banner_html = (
                f'<div class="warning-banner">{_esc(t["metrics_warning_prefix"])} '
                f'<code>{_esc(metrics_warning)}</code></div>'
            )

        planned_sub = ""
        if stats.get("planned_items", 0) > 0:
            planned_sub = f' <span style="font-size: 14px; color: var(--text-sub);">(+{int(stats["planned_items"])} {_esc(t["planned_suffix"])})</span>'

        comp_rate = stats.get("completion_rate_percent")
        comp_disp = f"{comp_rate}%" if comp_rate is not None else "N/A"

        lt_disp = f"{dora_stats['lead_time_hours']}h" if dora_stats.get("has_lead_time_data") else "N/A"
        mttr_disp = f"{dora_stats['mttr_hours']}h" if dora_stats.get("has_incident_data") else "N/A"
        df_disp = f"{dora_stats['deployment_frequency_per_week']}/wk" if dora_stats.get("has_deployment_data") else "N/A"
        cfr_disp = f"{dora_stats['change_failure_rate_pct']}%" if dora_stats.get("has_deployment_data") else "N/A"
        rework_disp = f"{dora_stats.get('deployment_rework_rate_pct', 0.0)}%" if dora_stats.get("has_deployment_data") else "N/A"
        fdrt_disp = (
            f"{dora_stats.get('failed_deployment_recovery_time_hours', 0.0)}h"
            if dora_stats.get("has_failed_deploy_recovery_data")
            else "N/A"
        )
        sdd_disp = f"{sdd_stats['sdd_task_ratio_pct']}%" if sdd_stats.get("has_task_data") else "N/A"

        html_content = f"""<!DOCTYPE html>
<html lang="{eff_lang}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>NGPowers SDLC Analytics Dashboard</title>
    <style>
        :root {{
            --bg-color: #0f172a;
            --card-bg: #1e293b;
            --text-main: #f8fafc;
            --text-sub: #94a3b8;
            --accent-blue: #38bdf8;
            --accent-green: #4ade80;
            --accent-red: #f87171;
            --accent-purple: #c084fc;
            --accent-yellow: #fbbf24;
        }}
        body {{
            font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            background-color: var(--bg-color);
            color: var(--text-main);
            margin: 0;
            padding: 24px;
        }}
        .header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 24px;
            border-bottom: 1px solid #334155;
            padding-bottom: 16px;
        }}
        .header h1 {{ margin: 0; font-size: 24px; color: var(--accent-blue); }}
        .warning-banner {{
            padding: 12px 16px;
            border-radius: 8px;
            background: #fbbf2422;
            color: #fde68a;
            border: 1px solid #fbbf24;
            margin-bottom: 20px;
            font-size: 14px;
        }}
        .metrics-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 16px;
            margin-bottom: 24px;
        }}
        .card {{
            background-color: var(--card-bg);
            border-radius: 12px;
            padding: 16px;
            border: 1px solid #334155;
        }}
        .card-title {{ font-size: 13px; color: var(--text-sub); margin-bottom: 6px; }}
        .card-value {{ font-size: 24px; font-weight: bold; }}
        .val-blue {{ color: var(--accent-blue); }}
        .val-green {{ color: var(--accent-green); }}
        .val-red {{ color: var(--accent-red); }}
        .val-purple {{ color: var(--accent-purple); }}
        .val-yellow {{ color: var(--accent-yellow); }}
        .controls-bar {{
            display: flex;
            gap: 12px;
            margin-bottom: 20px;
            background: var(--card-bg);
            padding: 12px;
            border-radius: 8px;
            border: 1px solid #334155;
        }}
        .controls-bar input, .controls-bar select {{
            background: #0f172a;
            color: #fff;
            border: 1px solid #475569;
            padding: 8px 12px;
            border-radius: 6px;
            font-size: 14px;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            background: var(--card-bg);
            border-radius: 8px;
            overflow: hidden;
            border: 1px solid #334155;
        }}
        th, td {{
            padding: 12px 16px;
            text-align: left;
            border-bottom: 1px solid #334155;
        }}
        th {{ background: #0f172a; color: var(--text-sub); font-size: 13px; }}
        tr:hover {{ background: #26334d; cursor: pointer; }}
        .badge {{
            padding: 4px 8px;
            border-radius: 4px;
            font-size: 12px;
            font-weight: bold;
        }}
        .badge-phase {{ background: #0284c7; color: #fff; }}
        .badge-planned {{ background: #475569; color: #e2e8f0; }}
        .badge-open {{ background: #991b1b; color: #fca5a5; }}
        .badge-resolved {{ background: #166534; color: #86efac; }}

        /* Modal Styles */
        .modal-backdrop {{
            display: none;
            position: fixed;
            top: 0; left: 0; width: 100%; height: 100%;
            background: rgba(0,0,0,0.7);
            justify-content: center;
            align-items: center;
            z-index: 1000;
        }}
        .modal {{
            background: var(--card-bg);
            width: 80%;
            max-width: 900px;
            max-height: 85vh;
            border-radius: 12px;
            border: 1px solid #475569;
            display: flex;
            flex-direction: column;
            overflow: hidden;
        }}
        .modal-header {{
            padding: 16px 24px;
            background: #0f172a;
            border-bottom: 1px solid #334155;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .modal-body {{
            padding: 24px;
            overflow-y: auto;
        }}
        .close-btn {{
            cursor: pointer;
            font-size: 20px;
            color: var(--text-sub);
        }}
        .tabs {{
            display: flex;
            gap: 12px;
            border-bottom: 1px solid #334155;
            margin-bottom: 16px;
        }}
        .tab {{
            padding: 8px 16px;
            cursor: pointer;
            color: var(--text-sub);
            border-bottom: 2px solid transparent;
        }}
        .tab.active {{
            color: var(--accent-blue);
            border-bottom-color: var(--accent-blue);
            font-weight: bold;
        }}
    </style>
</head>
<body>
    <div class="header">
        <h1>NGPowers SDLC Analytics Dashboard</h1>
        <div style="color: var(--text-sub);">NGPowers SDLC Framework (Offline)</div>
    </div>
    {warning_banner_html}

    <div class="metrics-grid">
        <div class="card">
            <div class="card-title">{_esc(t['total_tasks'])}</div>
            <div class="card-value val-blue">{stats['total_tasks']}{planned_sub}</div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['completed_tasks'])}</div>
            <div class="card-value val-green">{stats['completed_tasks']} ({_esc(comp_disp)})</div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['qa_defects'])}</div>
            <div class="card-value val-red">{stats['open_defects']} <span style="font-size: 18px; color: var(--accent-green);">/ {stats['resolved_defects']}</span></div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['ciso_vulns'])}</div>
            <div class="card-value val-purple">{stats['open_vulnerabilities']} <span style="font-size: 18px; color: var(--accent-green);">/ {stats['mitigated_vulnerabilities']}</span></div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['handoffs'])}</div>
            <div class="card-value val-yellow">{stats['total_agent_handoffs']}</div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['card_dora_lt_mttr'])}</div>
            <div class="card-value val-blue">{_esc(lt_disp)} / {_esc(mttr_disp)}</div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['card_dora_df_cfr'])}</div>
            <div class="card-value val-green">{_esc(df_disp)} ({_esc(cfr_disp)})</div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['card_dora_rework_fdrt'])}</div>
            <div class="card-value val-yellow">{_esc(rework_disp)} / {_esc(fdrt_disp)}</div>
        </div>
        <div class="card">
            <div class="card-title">{_esc(t['card_sdd_spof'])}</div>
            <div class="card-value val-purple">{_esc(sdd_disp)} / <span style="color: var(--accent-red);">{_esc(spof_count)}</span></div>
        </div>
    </div>

    <div class="controls-bar">
        <input type="text" id="searchInput" placeholder="{_esc(t['search_placeholder'])}" style="flex: 1;" onkeyup="filterTasks()">
        <select id="phaseFilter" onchange="filterTasks()">
            <option value="all">{_esc(t['all_phases'])}</option>
            <option value="0">Phase 0 (Purpose)</option>
            <option value="1">Phase 1 (PRD / Design)</option>
            <option value="2">Phase 2 (Plan)</option>
            <option value="3">Phase 3 (Coding)</option>
            <option value="4">Phase 4 (Verify / QA)</option>
        </select>
        <select id="statusFilter" onchange="filterTasks()">
            <option value="all">{_esc(t['all_statuses'])}</option>
            <option value="active">{_esc(t['status_active'])}</option>
            <option value="completed">{_esc(t['status_completed'])}</option>
            <option value="planned">{_esc(t['status_planned'])}</option>
        </select>
    </div>

    <h2>{_esc(t['tasks_heading'])}</h2>
    <table id="tasksTable">
        <thead>
            <tr>
                <th>Feature ID</th>
                <th>Git Branch</th>
                <th>{_esc(t['col_phase'])}</th>
                <th>{_esc(t['col_status'])}</th>
                <th>{_esc(t['col_defects'])}</th>
                <th>{_esc(t['col_vulns'])}</th>
                <th>{_esc(t['col_actions'])}</th>
            </tr>
        </thead>
        <tbody id="tasksTableBody">
            <!-- Dynamic rows -->
        </tbody>
    </table>

    <div style="margin-top: 32px;">
        <h2>{_esc(t['hotspot_heading'])}</h2>
        <table>
            <thead>
                <tr>
                    <th>{_esc(t['col_file'])}</th>
                    <th>{_esc(t['col_issues'])}</th>
                </tr>
            </thead>
            <tbody id="hotspotsTableBody">
                <!-- Dynamic hotspots -->
            </tbody>
        </table>
    </div>

    <!-- Modal for Task Details -->
    <div class="modal-backdrop" id="modalBackdrop">
        <div class="modal">
            <div class="modal-header">
                <h2 id="modalTitle" style="margin:0; font-size: 18px;">{_esc(t['modal_title'])}</h2>
                <span class="close-btn" onclick="closeModal()">&times;</span>
            </div>
            <div class="modal-body">
                <div class="tabs">
                    <div class="tab active" data-tab="timeline" onclick="switchTab('timeline')">{_esc(t['tab_timeline'])}</div>
                    <div class="tab" data-tab="ciso" onclick="switchTab('ciso')">{_esc(t['tab_ciso'])}</div>
                    <div class="tab" data-tab="qa" onclick="switchTab('qa')">{_esc(t['tab_qa'])}</div>
                    <div class="tab" data-tab="artifacts" onclick="switchTab('artifacts')">{_esc(t['tab_artifacts'])}</div>
                </div>
                <div id="tabContent"></div>
            </div>
        </div>
    </div>

    <script>
        const allTasks = {tasks_data_serialized};
        const hotspots = {hotspots_serialized};
        const planningStatuses = new Set({planning_statuses_serialized});
        const I18N = {js_labels_serialized};
        let currentModalTask = null;
        let activeTab = 'timeline';

        function escapeHtml(val) {{
            return String(val ?? '').replace(/[&<>"']/g, function(ch) {{
                return {{'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}}[ch];
            }});
        }}

        function taskStatusBucket(status) {{
            const s = String(status || 'active').toLowerCase();
            if (s === 'completed') return 'completed';
            if (planningStatuses.has(s)) return 'planned';
            return 'active';
        }}

        function renderStatusBadge(status) {{
            const bucket = taskStatusBucket(status);
            if (bucket === 'completed') {{
                return `<span class="badge badge-resolved">${{escapeHtml(I18N.lbl_completed)}}</span>`;
            }}
            if (bucket === 'planned') {{
                return `<span class="badge badge-planned">${{escapeHtml(I18N.lbl_planned)}}</span>`;
            }}
            return `<span class="badge badge-phase">${{escapeHtml(I18N.lbl_active)}}</span>`;
        }}

        function renderTable(tasks) {{
            const tbody = document.getElementById('tasksTableBody');
            tbody.innerHTML = '';
            tasks.forEach(t => {{
                const tr = document.createElement('tr');
                tr.onclick = () => openModal(t);
                const phaseNum = Number(t.current_phase) || 0;
                const openDef = Number(t.open_defects) || 0;
                const resDef = Number(t.resolved_defects) || 0;
                const openVuln = Number(t.open_vulns) || 0;
                const mitVuln = Number(t.mitigated_vulns) || 0;
                tr.innerHTML = `
                    <td><strong>${{escapeHtml(t.task_id)}}</strong></td>
                    <td><code>${{escapeHtml(t.branch_name)}}</code></td>
                    <td><span class="badge badge-phase">Phase ${{phaseNum}}</span></td>
                    <td>${{renderStatusBadge(t.status)}}</td>
                    <td>${{openDef > 0 ? `<span class="badge badge-open">${{openDef}} ${{escapeHtml(I18N.lbl_open)}}</span>` : `<span style="color:#86efac;">0 ${{escapeHtml(I18N.lbl_open)}}</span>`}} (${{resDef}} ${{escapeHtml(I18N.lbl_fixed)}})</td>
                    <td>${{openVuln > 0 ? `<span class="badge badge-open">${{openVuln}} ${{escapeHtml(I18N.lbl_open)}}</span>` : `<span style="color:#86efac;">0 ${{escapeHtml(I18N.lbl_open)}}</span>`}} (${{mitVuln}} ${{escapeHtml(I18N.lbl_mitigated)}})</td>
                    <td><button style="background:#0284c7; color:#fff; border:none; padding:4px 8px; border-radius:4px; cursor:pointer;">${{escapeHtml(I18N.lbl_details)}}</button></td>
                `;
                tbody.appendChild(tr);
            }});
        }}

        function renderHotspots() {{
            const tbody = document.getElementById('hotspotsTableBody');
            tbody.innerHTML = '';
            hotspots.forEach(h => {{
                const tr = document.createElement('tr');
                tr.innerHTML = `<td><code>${{escapeHtml(h.file)}}</code></td><td><strong style="color:#f87171;">${{Number(h.issues) || 0}} ${{escapeHtml(I18N.issues_unit)}}</strong></td>`;
                tbody.appendChild(tr);
            }});
        }}

        function filterTasks() {{
            const search = document.getElementById('searchInput').value.toLowerCase();
            const phase = document.getElementById('phaseFilter').value;
            const status = document.getElementById('statusFilter').value;

            const filtered = allTasks.filter(t => {{
                const matchSearch = String(t.task_id || '').toLowerCase().includes(search) || String(t.branch_name || '').toLowerCase().includes(search);
                const matchPhase = phase === 'all' || String(t.current_phase) === phase;
                const matchStatus = status === 'all' || taskStatusBucket(t.status) === status;
                return matchSearch && matchPhase && matchStatus;
            }});

            renderTable(filtered);
        }}

        function openModal(task) {{
            currentModalTask = task;
            document.getElementById('modalTitle').innerText = `${{I18N.modal_title}}: ${{task.task_id}} (${{task.branch_name}})`;
            document.getElementById('modalBackdrop').style.display = 'flex';
            switchTab('timeline');
        }}

        function closeModal() {{
            document.getElementById('modalBackdrop').style.display = 'none';
        }}

        function switchTab(tabName) {{
            activeTab = tabName;
            document.querySelectorAll('.tab').forEach(t => {{
                t.classList.toggle('active', t.dataset.tab === tabName);
            }});

            const content = document.getElementById('tabContent');
            if (!currentModalTask) return;

            if (tabName === 'timeline') {{
                let html = `<h4>${{escapeHtml(I18N.modal_timeline_h)}}</h4>`;
                if (!currentModalTask.handoffs_list.length) {{
                    html += `<p style="color:#94a3b8;">${{escapeHtml(I18N.modal_timeline_empty)}}</p>`;
                }} else {{
                    html += '<ul>';
                    currentModalTask.handoffs_list.forEach(h => {{
                        html += `<li><strong>${{escapeHtml(h.timestamp)}}</strong>: <code>${{escapeHtml(h.sender)}}</code> &rarr; <code>${{escapeHtml(h.recipient)}}</code> (Action: <i>${{escapeHtml(h.action)}}</i>)</li>`;
                    }});
                    html += '</ul>';
                }}
                content.innerHTML = html;
            }} else if (tabName === 'ciso') {{
                let html = `<h4>${{escapeHtml(I18N.modal_ciso_h)}}</h4>`;
                if (currentModalTask.vulns_list.length === 0) {{
                    html += `<p style="color:#86efac;">${{escapeHtml(I18N.modal_ciso_empty)}}</p>`;
                }} else {{
                    html += '<ul>';
                    currentModalTask.vulns_list.forEach(v => {{
                        html += `<li><strong style="color:#f87171;">[${{escapeHtml(String(v.severity || '').toUpperCase())}}]</strong> <code>${{escapeHtml(v.file_path)}}:${{escapeHtml(v.line_number)}}</code> - ${{escapeHtml(v.description)}} (Status: <b>${{escapeHtml(v.status)}}</b>)</li>`;
                    }});
                    html += '</ul>';
                }}
                content.innerHTML = html;
            }} else if (tabName === 'qa') {{
                let html = `<h4>${{escapeHtml(I18N.modal_qa_h)}}</h4>`;
                if (currentModalTask.defects_list.length === 0) {{
                    html += `<p style="color:#86efac;">${{escapeHtml(I18N.modal_qa_empty)}}</p>`;
                }} else {{
                    html += '<ul>';
                    currentModalTask.defects_list.forEach(d => {{
                        html += `<li><code>${{escapeHtml(d.file_path)}}:${{escapeHtml(d.line_number)}}</code> - ${{escapeHtml(d.description)}} (Status: <b>${{escapeHtml(d.status)}}</b>)</li>`;
                    }});
                    html += '</ul>';
                }}
                content.innerHTML = html;
            }} else if (tabName === 'artifacts') {{
                content.innerHTML = `<h4>${{escapeHtml(I18N.modal_art_h)}}</h4><p>${{escapeHtml(I18N.modal_art_dir)}} <code>${{escapeHtml(currentModalTask.artifact_dir)}}</code></p>`;
            }}
        }}

        // Initial Render
        renderTable(allTasks);
        renderHotspots();
    </script>
</body>
</html>
"""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html_content)

        return {"status": "success", "message": f"Enterprise Dashboard exported to: {output_path}", "output_path": output_path}
