#!/usr/bin/env python3
"""HTML feature report and Enterprise SDLC dashboard rendering mixin for StateDB."""

import html as html_lib
import json
import os
import sqlite3
import sys


def _esc(val) -> str:
    return html_lib.escape(str(val if val is not None else ""), quote=True)


def _safe_script_json(serialized: str) -> str:
    return serialized.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


_I18N = {
    "en": {
        "task_info": "Task Details",
        "current_phase": "Current SDLC Phase:",
        "artifacts": "Artifacts:",
        "handoff_timeline": "Handoff Timeline",
        "total_tasks": "Total SDLC Tasks",
        "completed_tasks": "Completed Tasks",
        "qa_defects": "QA Defects (Open / Resolved)",
        "ciso_vulns": "CISO Vulnerabilities (Open / Mitigated)",
        "handoffs": "Handoffs",
        "search_placeholder": "Search by task ID or branch...",
        "all_phases": "All phases (Phase 0-4)",
        "all_statuses": "All statuses",
        "status_active": "Active",
        "status_completed": "Completed",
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
        "modal_timeline_h": "Agent Handoff Timeline",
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
        "artifacts": "Артефакты:",
        "handoff_timeline": "Handoff Timeline (Передача ответственности)",
        "total_tasks": "Всего задач SDLC",
        "completed_tasks": "Завершено задач",
        "qa_defects": "Дефекты QA (Открытые / Закрытые)",
        "ciso_vulns": "CISO Уязвимости (Открытые / Смягченные)",
        "handoffs": "Передачи Handoffs",
        "search_placeholder": "Поиск по ID задачи или ветке...",
        "all_phases": "Все фазы (Phase 0-4)",
        "all_statuses": "Все статусы",
        "status_active": "Active (В работе)",
        "status_completed": "Completed (Завершено)",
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
        "modal_timeline_h": "Лента передачи контекста между ИИ-агентами (Handoff Timeline)",
        "modal_ciso_h": "Статус CISO Уязвимостей Безопасности",
        "modal_ciso_empty": "Уязвимостей не обнаружено.",
        "modal_qa_h": "Реестр дефектов QA",
        "modal_qa_empty": "Дефектов не найдено.",
        "modal_art_h": "Артефакты задачи",
        "modal_art_dir": "Директория артефактов:",
    },
}


class StateDBReportsMixin:
    """Mixin providing standalone HTML report exporters for StateDB."""

    def _resolve_report_lang(self, lang=None) -> str:
        if lang:
            return "ru" if str(lang).lower().startswith("ru") else "en"
        try:
            from ngpowers.core.config import resolve_project_language, resolve_project_root_from_db
            proj_root = resolve_project_root_from_db(db_path=self.db_path)
            return "ru" if resolve_project_language(proj_root) == "ru" else "en"
        except Exception:
            return "en"

    def export_feature_html_report(self, task_id, output_path=None, lang=None):
        """Generate focused Single-Feature HTML Report for a specific task_id (sdlc_report_<task_id>.html)."""
        eff_lang = self._resolve_report_lang(lang)
        t = _I18N[eff_lang]
        rep = self.get_feature_report(task_id)
        if rep.get("status") == "error":
            return rep

        f = rep["feature_report"]

        if not output_path:
            db_dir = os.path.dirname(self.db_path)
            output_path = os.path.join(db_dir, "reports", f"sdlc_report_{task_id}.html")

        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        verdict_color = "#4ade80" if f["gate_verdict"] == "PASSED" else "#f87171"
        e_task = _esc(task_id)
        e_verdict = _esc(f["gate_verdict"])
        e_fid = _esc(f["task_id"])
        e_branch = _esc(f["branch_name"])
        e_phase = _esc(f["current_phase"])
        e_art = _esc(f["artifact_dir"])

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
            margin-bottom: 24px;
        }}
        code {{ background: #0f172a; padding: 2px 6px; border-radius: 4px; color: #38bdf8; }}
        table {{ width: 100%; border-collapse: collapse; margin-top: 12px; }}
        th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid #334155; }}
        th {{ background: #0f172a; color: #94a3b8; }}
    </style>
</head>
<body>
    <h1>🚀 NGPowers Feature Pipeline Report: {e_task}</h1>
    
    <div class="verdict-banner">
        GATE VERDICT: {e_verdict}
    </div>

    <div class="card">
        <h3>{t['task_info']}</h3>
        <p><strong>Feature ID:</strong> {e_fid}</p>
        <p><strong>Git Branch:</strong> <code>{e_branch}</code></p>
        <p><strong>{t['current_phase']}</strong> Phase {e_phase}</p>
        <p><strong>{t['artifacts']}</strong> <code>{e_art}</code></p>
    </div>

    <div class="card">
        <h3>🛡️ CISO Security Gate ({int(f['ciso_vulnerabilities']['open_count'])} Open / {int(f['ciso_vulnerabilities']['mitigated_count'])} Mitigated)</h3>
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

        html_content += """
            </tbody>
        </table>
    </div>

    <div class="card">
        <h3>🐞 QA Defects Gate</h3>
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

        html_content += """
            </tbody>
        </table>
    </div>

    <div class="card">
        <h3>{t['handoff_timeline']}</h3>
        <ul>
"""
        for h in f["handoff_timeline"]:
            html_content += f"<li><b>{_esc(h['timestamp'])}</b>: <code>{_esc(h['sender'])}</code> ➔ <code>{_esc(h['recipient'])}</code> (Action: <i>{_esc(h['action'])}</i>)</li>"

        html_content += """
        </ul>
    </div>
</body>
</html>
"""
        with open(output_path, "w", encoding="utf-8") as file:
            file.write(html_content)

        return {"status": "success", "message": f"Single Feature HTML report exported to: {output_path}", "output_path": output_path}

    def export_html_dashboard(self, output_path=None, lang=None):
        """Generate interactive Enterprise SDLC Analytics Dashboard with Drill-Down Explorer & Chart.js."""
        eff_lang = self._resolve_report_lang(lang)
        t = _I18N[eff_lang]
        stats = self.get_analytics_stats()["sdlc_analytics"]

        # Fetch full tasks with defect and vuln counters
        raw_tasks = self.run_query("""
            SELECT t.task_id, t.branch_name, t.current_phase, t.status, t.updated_at,
                   (SELECT COUNT(*) FROM defects d WHERE d.task_id = t.task_id AND d.status = 'open') as open_def,
                   (SELECT COUNT(*) FROM defects d WHERE d.task_id = t.task_id AND d.status = 'resolved') as res_def,
                   (SELECT COUNT(*) FROM vulnerabilities v WHERE v.task_id = t.task_id AND v.status = 'open') as open_vuln,
                   (SELECT COUNT(*) FROM vulnerabilities v WHERE v.task_id = t.task_id AND v.status = 'mitigated') as mit_vuln
            FROM tasks t ORDER BY t.updated_at DESC;
        """)

        all_tasks_json = []
        for r in raw_tasks:
            t_id = r[0]
            defects = self.get_defects(t_id)
            vulns = self.get_vulnerabilities(t_id)
            handoffs = self.get_handoffs(t_id)
            art_dir = self.get_artifact_dir(t_id).get("artifact_dir", "N/A")

            all_tasks_json.append({
                "task_id": t_id,
                "branch_name": r[1],
                "current_phase": r[2],
                "status": r[3],
                "updated_at": r[4],
                "open_defects": r[5],
                "resolved_defects": r[6],
                "open_vulns": r[7],
                "mitigated_vulns": r[8],
                "defects_list": defects,
                "vulns_list": vulns,
                "handoffs_list": handoffs,
                "artifact_dir": art_dir,
            })

        if not output_path:
            db_dir = os.path.dirname(self.db_path)
            output_path = os.path.join(db_dir, "reports", "sdlc_dashboard.html")

        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        tasks_data_serialized = _safe_script_json(json.dumps(all_tasks_json, ensure_ascii=False))
        hotspots_serialized = _safe_script_json(json.dumps(stats["hotspot_files"], ensure_ascii=False))

        dora_stats = {"lead_time_hours": 0.0, "deployment_frequency_per_week": 0.0, "change_failure_rate_pct": 0.0, "mttr_hours": 0.0}
        sdd_stats = {"sdd_task_ratio_pct": 100.0}
        spof_count = 0
        try:
            from ngpowers.ops.metrics_exporter import compute_metrics
            proj_dir = os.path.dirname(os.path.dirname(os.path.abspath(self.db_path)))
            m_data = compute_metrics(project_root=proj_dir, db_path=self.db_path)
            dora_stats = m_data.get("dora", dora_stats)
            sdd_stats = m_data.get("sdd", sdd_stats)
            spof_count = m_data.get("competency", {}).get("spof_count", 0)
        except (ImportError, OSError, sqlite3.Error) as exc:
            print(f"Warning: Could not compute dashboard metrics: {exc}", file=sys.stderr)

        html_content = f"""<!DOCTYPE html>
<html lang="{eff_lang}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>NGPowers Enterprise SDLC Intelligence Explorer</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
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
        .card-value {{ font-size: 28px; font-weight: bold; }}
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
        <h1>🚀 NGPowers Enterprise SDLC Intelligence Explorer</h1>
        <div style="color: var(--text-sub);">NGPowers SDLC Framework</div>
    </div>

    <div class="metrics-grid">
        <div class="card">
            <div class="card-title">{t['total_tasks']}</div>
            <div class="card-value val-blue">{stats['total_tasks']}</div>
        </div>
        <div class="card">
            <div class="card-title">{t['completed_tasks']}</div>
            <div class="card-value val-green">{stats['completed_tasks']} ({stats['completion_rate_percent']}%)</div>
        </div>
        <div class="card">
            <div class="card-title">{t['qa_defects']}</div>
            <div class="card-value val-red">{stats['open_defects']} <span style="font-size: 20px; color: var(--accent-green);">/ {stats['resolved_defects']}</span></div>
        </div>
        <div class="card">
            <div class="card-title">{t['ciso_vulns']}</div>
            <div class="card-value val-purple">{stats['open_vulnerabilities']} <span style="font-size: 20px; color: var(--accent-green);">/ {stats['mitigated_vulnerabilities']}</span></div>
        </div>
        <div class="card">
            <div class="card-title">{t['handoffs']}</div>
            <div class="card-value val-yellow">{stats['total_agent_handoffs']}</div>
        </div>
        <div class="card">
            <div class="card-title">DORA Lead Time / MTTR</div>
            <div class="card-value val-blue">{dora_stats['lead_time_hours']}h / {dora_stats['mttr_hours']}h</div>
        </div>
        <div class="card">
            <div class="card-title">Deploy Freq / CFR</div>
            <div class="card-value val-green">{dora_stats['deployment_frequency_per_week']}/wk ({dora_stats['change_failure_rate_pct']}%)</div>
        </div>
        <div class="card">
            <div class="card-title">SDD Coverage / SPOF</div>
            <div class="card-value val-purple">{sdd_stats['sdd_task_ratio_pct']}% / <span style="color: var(--accent-red);">{spof_count}</span></div>
        </div>
    </div>

    <div class="controls-bar">
        <input type="text" id="searchInput" placeholder="{t['search_placeholder']}" style="flex: 1;" onkeyup="filterTasks()">
        <select id="phaseFilter" onchange="filterTasks()">
            <option value="all">{t['all_phases']}</option>
            <option value="0">Phase 0 (Purpose)</option>
            <option value="1">Phase 1 (PRD / Design)</option>
            <option value="2">Phase 2 (Plan)</option>
            <option value="3">Phase 3 (Coding)</option>
            <option value="4">Phase 4 (Verify / QA)</option>
        </select>
        <select id="statusFilter" onchange="filterTasks()">
            <option value="all">{t['all_statuses']}</option>
            <option value="active">{t['status_active']}</option>
            <option value="completed">{t['status_completed']}</option>
        </select>
    </div>

    <h2>{t['tasks_heading']}</h2>
    <table id="tasksTable">
        <thead>
            <tr>
                <th>Feature ID</th>
                <th>Git Branch</th>
                <th>{t['col_phase']}</th>
                <th>{t['col_status']}</th>
                <th>{t['col_defects']}</th>
                <th>{t['col_vulns']}</th>
                <th>{t['col_actions']}</th>
            </tr>
        </thead>
        <tbody id="tasksTableBody">
            <!-- Dynamic rows -->
        </tbody>
    </table>

    <div style="margin-top: 32px;">
        <h2>{t['hotspot_heading']}</h2>
        <table>
            <thead>
                <tr>
                    <th>{t['col_file']}</th>
                    <th>{t['col_issues']}</th>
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
                <h2 id="modalTitle" style="margin:0; font-size: 18px;">{t['modal_title']}</h2>
                <span class="close-btn" onclick="closeModal()">&times;</span>
            </div>
            <div class="modal-body">
                <div class="tabs">
                    <div class="tab active" data-tab="timeline" onclick="switchTab('timeline')">Handoff Timeline</div>
                    <div class="tab" data-tab="ciso" onclick="switchTab('ciso')">CISO Security</div>
                    <div class="tab" data-tab="qa" onclick="switchTab('qa')">QA Defects</div>
                    <div class="tab" data-tab="artifacts" onclick="switchTab('artifacts')">Artifacts</div>
                </div>
                <div id="tabContent"></div>
            </div>
        </div>
    </div>

    <script>
        const allTasks = {tasks_data_serialized};
        const hotspots = {hotspots_serialized};
        let currentModalTask = null;
        let activeTab = 'timeline';

        function escapeHtml(val) {{
            return String(val ?? '').replace(/[&<>"']/g, function(ch) {{
                return {{'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}}[ch];
            }});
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
                    <td>${{t.status === 'completed' ? '<span class="badge badge-resolved">Completed</span>' : '<span class="badge badge-phase">Active</span>'}}</td>
                    <td>${{openDef > 0 ? `<span class="badge badge-open">${{openDef}} Open</span>` : '<span style="color:#86efac;">0 Open</span>'}} (${{resDef}} Fixed)</td>
                    <td>${{openVuln > 0 ? `<span class="badge badge-open">${{openVuln}} Open</span>` : '<span style="color:#86efac;">0 Open</span>'}} (${{mitVuln}} Mitigated)</td>
                    <td><button style="background:#0284c7; color:#fff; border:none; padding:4px 8px; border-radius:4px; cursor:pointer;">Details</button></td>
                `;
                tbody.appendChild(tr);
            }});
        }}

        function renderHotspots() {{
            const tbody = document.getElementById('hotspotsTableBody');
            tbody.innerHTML = '';
            hotspots.forEach(h => {{
                const tr = document.createElement('tr');
                tr.innerHTML = `<td><code>${{escapeHtml(h.file)}}</code></td><td><strong style="color:#f87171;">${{Number(h.issues) || 0}} {t['issues_unit']}</strong></td>`;
                tbody.appendChild(tr);
            }});
        }}

        function filterTasks() {{
            const search = document.getElementById('searchInput').value.toLowerCase();
            const phase = document.getElementById('phaseFilter').value;
            const status = document.getElementById('statusFilter').value;

            const filtered = allTasks.filter(t => {{
                const matchSearch = t.task_id.toLowerCase().includes(search) || t.branch_name.toLowerCase().includes(search);
                const matchPhase = phase === 'all' || t.current_phase.toString() === phase;
                const matchStatus = status === 'all' || t.status === status;
                return matchSearch && matchPhase && matchStatus;
            }});

            renderTable(filtered);
        }}

        function openModal(task) {{
            currentModalTask = task;
            document.getElementById('modalTitle').innerText = `{t['modal_title']}: ${{task.task_id}} (${{task.branch_name}})`;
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
                let html = '<h4>{t['modal_timeline_h']}</h4><ul>';
                currentModalTask.handoffs_list.forEach(h => {{
                    html += `<li><strong>${{escapeHtml(h.timestamp)}}</strong>: <code>${{escapeHtml(h.sender)}}</code> ➔ <code>${{escapeHtml(h.recipient)}}</code> (Action: <i>${{escapeHtml(h.action)}}</i>)</li>`;
                }});
                html += '</ul>';
                content.innerHTML = html;
            }} else if (tabName === 'ciso') {{
                let html = '<h4>{t['modal_ciso_h']}</h4>';
                if (currentModalTask.vulns_list.length === 0) {{
                    html += '<p style="color:#86efac;">{t['modal_ciso_empty']}</p>';
                }} else {{
                    html += '<ul>';
                    currentModalTask.vulns_list.forEach(v => {{
                        html += `<li><strong style="color:#f87171;">[${{escapeHtml(String(v.severity || '').toUpperCase())}}]</strong> <code>${{escapeHtml(v.file_path)}}:${{escapeHtml(v.line_number)}}</code> - ${{escapeHtml(v.description)}} (Status: <b>${{escapeHtml(v.status)}}</b>)</li>`;
                    }});
                    html += '</ul>';
                }}
                content.innerHTML = html;
            }} else if (tabName === 'qa') {{
                let html = '<h4>{t['modal_qa_h']}</h4>';
                if (currentModalTask.defects_list.length === 0) {{
                    html += '<p style="color:#86efac;">{t['modal_qa_empty']}</p>';
                }} else {{
                    html += '<ul>';
                    currentModalTask.defects_list.forEach(d => {{
                        html += `<li><code>${{escapeHtml(d.file_path)}}:${{escapeHtml(d.line_number)}}</code> - ${{escapeHtml(d.description)}} (Status: <b>${{escapeHtml(d.status)}}</b>)</li>`;
                    }});
                    html += '</ul>';
                }}
                content.innerHTML = html;
            }} else if (tabName === 'artifacts') {{
                content.innerHTML = `<h4>{t['modal_art_h']}</h4><p>{t['modal_art_dir']} <code>${{escapeHtml(currentModalTask.artifact_dir)}}</code></p>`;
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
