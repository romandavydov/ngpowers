#!/usr/bin/env python3
"""
event_dashboard.py - Local Web Cockpit (with P4 Session Token + Host/Origin CSRF & DNS-Rebinding shield),
Static HTML Snapshot Exporter, and CLI Inbox formatting for ngpowers-events.

Zero third-party web dependencies (stdlib http.server + self-contained HTML/CSS/JS).
"""

import argparse
import hmac
import html
import json
import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.acp_gate import restore_kill_switch, revoke_kill_switch
from ngpowers.events.daemon import EventDaemon
from ngpowers.events.doctor import EventDoctor
from ngpowers.events.store import EventStore, VALID_GROUP_STATUSES
from ngpowers.core.config import bootstrap_framework_paths, ensure_within_root, get_events_config, get_project_root

bootstrap_framework_paths()


def collect_dashboard_snapshot(project_root: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    """Collects unified state for Web Cockpit, static HTML export, and CLI/MCP views."""
    root = os.path.abspath(project_root or get_project_root())
    store = EventStore(project_root=root, db_path=db_path)
    daemon = EventDaemon(project_root=root, db_path=store.db_path)

    daemon_st = daemon.get_status()
    backlog = store.list_priority_backlog(limit=100)
    total_occ = sum(int(g.get("occurrence_count", 0)) for g in backlog)
    total_sup = sum(int(g.get("suppressed_pending_deploy_count", 0)) for g in backlog)
    compression_ratio = round(total_occ / max(1, len(backlog)), 2) if backlog else 1.0

    proposals = store.list_proposals(status="PENDING", limit=100)
    precision = store.get_proposal_precision_stats()
    sources = store.list_watermarks()

    rule_rows = store.db.run_query(
        """
        SELECT rule_id, name, origin, rule_type, pattern_spec_json, status,
               collision_count, shadow_hits, active_hits, rolled_back_reason, updated_at
        FROM dedup_rules ORDER BY updated_at DESC LIMIT 100;
        """
    ) or []
    dedup_rules = [
        {
            "rule_id": r[0],
            "name": r[1],
            "origin": r[2],
            "rule_type": r[3],
            "pattern_spec": r[4],
            "status": r[5],
            "collision_count": int(r[6] or 0),
            "shadow_hits": int(r[7] or 0),
            "active_hits": int(r[8] or 0),
            "rolled_back_reason": r[9] or "",
            "updated_at": r[10],
        }
        for r in rule_rows
    ]

    run_rows = store.db.run_query(
        """
        SELECT inbox_id, group_id, rule_id, action_tier, executor_used, shadow_simulated,
               worktree_path, brief_path, pr_url, status, token_input, token_output,
               cost_usd, started_at, finished_at, error_summary
        FROM event_inbox ORDER BY started_at DESC LIMIT 50;
        """
    ) or []
    inbox_runs = [
        {
            "inbox_id": r[0],
            "group_id": r[1],
            "rule_id": r[2],
            "action_tier": r[3],
            "executor_used": r[4],
            "shadow_simulated": bool(r[5]),
            "worktree_path": r[6] or "",
            "brief_path": r[7] or "",
            "pr_url": r[8] or "",
            "status": r[9],
            "token_input": int(r[10] or 0),
            "token_output": int(r[11] or 0),
            "cost_usd": float(r[12] or 0.0),
            "started_at": r[13],
            "finished_at": r[14],
            "error_summary": r[15] or "",
        }
        for r in run_rows
    ]

    audit_tail: List[Dict[str, Any]] = []
    audit_path = os.path.join(root, ".ngpowers", "audit.jsonl")
    if os.path.isfile(audit_path):
        try:
            with open(audit_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-20:]
            for line in reversed(lines):
                line = line.strip()
                if not line:
                    continue
                try:
                    audit_tail.append(json.loads(line))
                except ValueError:
                    continue
        except OSError:
            pass

    return {
        "project_root": root,
        "daemon": daemon_st,
        "summary": {
            "group_count": len(backlog),
            "total_occurrences": total_occ,
            "suppressed_pending_deploy": total_sup,
            "compression_ratio": compression_ratio,
            "pending_proposals": len(proposals),
            "sources_count": len(sources),
            "precision": precision,
        },
        "backlog": backlog,
        "proposals": proposals,
        "dedup_rules": dedup_rules,
        "sources": sources,
        "inbox_runs": inbox_runs,
        "audit_tail": audit_tail,
    }


def render_dashboard_html(snapshot: Dict[str, Any], *, api_token: str = "", is_static: bool = False) -> str:
    """Renders self-contained 4-tab HTML cockpit with zero external CDN requests and escaped data."""
    d = snapshot.get("daemon") or {}
    s = snapshot.get("summary") or {}
    bud = d.get("budget") or {}
    prec = s.get("precision") or {}

    def _e(val: Any) -> str:
        return html.escape(str(val if val is not None else ""))

    # Build Backlog rows
    backlog_rows = []
    for g in snapshot.get("backlog") or []:
        st = g.get("status", "NEW")
        badge_cls = "crit" if st in ("REGRESSION", "REGRESSION_OR_OVERDEDUP", "OUTAGE_META_INCIDENT") else (
            "warn" if st in ("AWAITING_REVIEW", "FIX_ROLLED_BACK", "FLAPPING") else "ok"
        )
        backlog_rows.append(
            f"<tr>"
            f"<td><code>{_e(g['group_id'])}</code></td>"
            f"<td><span class='badge {badge_cls}'>{_e(st)}</span></td>"
            f"<td>{_e(g['service_id'])}</td>"
            f"<td>{_e(g['severity']).upper()}</td>"
            f"<td><strong>{_e(g['priority_score'])}</strong></td>"
            f"<td>{_e(g['occurrence_count'])} <small>(sup: {_e(g['suppressed_pending_deploy_count'])})</small></td>"
            f"<td>{_e(g['title'])}</td>"
            f"</tr>"
        )
    backlog_html = "\n".join(backlog_rows) or "<tr><td colspan='7'>No event groups in backlog yet.</td></tr>"

    # Build Proposal cards
    status_options = "".join(f"<option value='{_e(st)}'>{_e(st)}</option>" for st in sorted(VALID_GROUP_STATUSES))
    prop_cards = []
    for p in snapshot.get("proposals") or []:
        pid = _e(p["proposal_id"])
        ev_items = "".join(f"<li>{_e(item)}</li>" for item in (p.get("evidence") or [])[:6])
        actions_html = ""
        if not is_static:
            actions_html = (
                f"<div class='actions'>"
                f"<button class='btn ok' onclick=\"decideProposal('{pid}','APPROVED')\">Approve</button>"
                f"<select id='ov-{pid}'>{status_options}</select>"
                f"<input id='rs-{pid}' placeholder='Reason (optional)' />"
                f"<button class='btn warn' onclick=\"decideProposal('{pid}','OVERRIDDEN')\">Override</button>"
                f"<button class='btn crit' onclick=\"decideProposal('{pid}','REJECTED')\">Reject</button>"
                f"</div>"
            )
        prop_cards.append(
            f"<div class='card' id='card-{pid}'>"
            f"<div class='card-hdr'><code>{pid}</code> &middot; <strong>{_e(p['target_type'])}:{_e(p['target_id'])}</strong> "
            f"&middot; confidence <strong>{round(float(p.get('confidence', 0))*100)}%</strong></div>"
            f"<div>Recommended: <span class='badge warn'>{_e(p['recommended_action'])} &rarr; {_e(p['recommended_value'])}</span></div>"
            f"<p>{_e(p['rationale'])}</p>"
            f"<ul>{ev_items}</ul>"
            f"{actions_html}"
            f"</div>"
        )
    proposals_html = "\n".join(prop_cards) or "<p class='muted'>No pending Agent Proposals.</p>"

    # Build Sources & Rules rows
    src_rows = "".join(
        f"<tr><td><code>{_e(w['source_id'])}</code></td><td>{_e(w['connector_type'])}</td>"
        f"<td><span class='badge {'ok' if w['status']=='ok' else 'crit'}'>{_e(w['status'])}</span></td>"
        f"<td>{_e(w['consecutive_errors'])}</td><td>{_e(w['last_poll_at'])}</td><td>{_e(w['last_error'])}</td></tr>"
        for w in (snapshot.get("sources") or [])
    ) or "<tr><td colspan='6'>No connectors polled yet.</td></tr>"

    rule_rows = "".join(
        f"<tr><td><code>{_e(r['rule_id'])}</code></td><td>{_e(r['name'])}</td>"
        f"<td><span class='badge {'ok' if r['status']=='ACTIVE' else 'warn'}'>{_e(r['status'])}</span></td>"
        f"<td>{_e(r['collision_count'])}</td><td>{_e(r['shadow_hits'])}</td><td><code>{_e(r['pattern_spec'])}</code></td></tr>"
        for r in (snapshot.get("dedup_rules") or [])
    ) or "<tr><td colspan='6'>No custom or agent dedup rules yet.</td></tr>"

    # Build Run Console rows
    run_rows = "".join(
        f"<tr><td><code>{_e(r['inbox_id'])}</code></td><td><code>{_e(r['group_id'])}</code></td>"
        f"<td>{_e(r['action_tier'])}</td><td>{_e(r['executor_used'])}{' (SHADOW)' if r['shadow_simulated'] else ''}</td>"
        f"<td><span class='badge ok'>{_e(r['status'])}</span></td>"
        f"<td>${r['cost_usd']:.4f}</td><td>{_e(r['error_summary'] or r['pr_url'] or r['brief_path'])}</td></tr>"
        for r in (snapshot.get("inbox_runs") or [])
    ) or "<tr><td colspan='7'>No event runs recorded yet.</td></tr>"

    live_controls = ""
    if not is_static:
        ks_action = "restore" if d.get("kill_switch_active") else "revoke"
        ks_label = "Restore Kill-Switch" if d.get("kill_switch_active") else "EMERGENCY KILL-SWITCH"
        live_controls = (
            f"<button class='btn' onclick='runDoctor()'>Run Doctor</button>"
            f"<button class='btn crit' onclick=\"toggleKillSwitch('{ks_action}')\">{ks_label}</button>"
        )

    token_js = json.dumps(api_token)
    acc_pct = f"{prec['accepted_pct']}%" if prec.get("accepted_pct") is not None else "n/a"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>NGPowers Events Cockpit</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background:#0f172a; color:#e2e8f0; margin:0; padding:16px; }}
  .topbar {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; background:#1e293b; padding:12px 16px; border-radius:8px; margin-bottom:16px; }}
  .metrics {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:10px; margin-bottom:16px; }}
  .kpi {{ background:#1e293b; padding:12px; border-radius:8px; }}
  .kpi small {{ color:#94a3b8; display:block; }}
  .kpi strong {{ font-size:1.3rem; }}
  .tabs {{ display:flex; gap:8px; margin-bottom:12px; }}
  .tab-btn {{ background:#1e293b; color:#cbd5e1; border:1px solid #334155; padding:8px 14px; border-radius:6px; cursor:pointer; }}
  .tab-btn.active {{ background:#2563eb; color:#fff; border-color:#2563eb; }}
  .panel {{ display:none; background:#1e293b; padding:14px; border-radius:8px; }}
  .panel.active {{ display:block; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.9rem; }}
  th, td {{ text-align:left; padding:8px; border-bottom:1px solid #334155; }}
  .badge {{ padding:2px 8px; border-radius:999px; font-size:0.78rem; font-weight:600; }}
  .badge.ok {{ background:#14532d; color:#86efac; }}
  .badge.warn {{ background:#78350f; color:#fde68a; }}
  .badge.crit {{ background:#7f1d1d; color:#fca5a5; }}
  .card {{ background:#0f172a; border:1px solid #334155; border-radius:8px; padding:12px; margin-bottom:10px; }}
  .card-hdr {{ margin-bottom:6px; color:#93c5fd; }}
  .actions {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; align-items:center; }}
  .btn {{ background:#334155; color:#fff; border:none; padding:6px 12px; border-radius:6px; cursor:pointer; }}
  .btn.ok {{ background:#15803d; }}
  .btn.warn {{ background:#b45309; }}
  .btn.crit {{ background:#b91c1c; }}
  input, select {{ background:#1e293b; color:#e2e8f0; border:1px solid #475569; padding:5px 8px; border-radius:4px; }}
  .muted {{ color:#94a3b8; }}
</style>
</head>
<body>
  <div class="topbar">
    <div>
      <strong>NGPowers Events Cockpit</strong>
      <span class="badge {'warn' if d.get('shadow_mode') else 'ok'}">{'SHADOW MODE' if d.get('shadow_mode') else 'LIVE MODE'}</span>
      <span class="badge {'ok' if d.get('actual_state')=='RUNNING' else 'warn'}">Daemon: {_e(d.get('actual_state'))} (desired={_e(d.get('desired_state'))})</span>
      <span class="badge {'crit' if d.get('kill_switch_active') else 'ok'}">Kill-Switch: {'ACTIVE' if d.get('kill_switch_active') else 'OFF'}</span>
    </div>
    <div style="display:flex;gap:8px;align-items:center;">
      <span>Budget: <strong>${float(bud.get('total_spent_usd',0)):.2f} / ${float(bud.get('daily_limit_usd',5)):.2f}</strong> (P0 reserve ${float(bud.get('p0_reserve_usd',1.5)):.2f})</span>
      {live_controls}
    </div>
  </div>

  <div class="metrics">
    <div class="kpi"><small>Error Groups</small><strong>{_e(s.get('group_count', 0))}</strong></div>
    <div class="kpi"><small>Compression</small><strong>{_e(s.get('total_occurrences', 0))} &rarr; {_e(s.get('group_count', 0))} ({_e(s.get('compression_ratio', 1))}x)</strong></div>
    <div class="kpi"><small>Pending Proposals</small><strong>{_e(s.get('pending_proposals', 0))}</strong></div>
    <div class="kpi"><small>Proposal Precision (P5)</small><strong>{_e(acc_pct)}</strong></div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" onclick="showTab('backlog', this)">1. Backlog (Inbox)</button>
    <button class="tab-btn" onclick="showTab('proposals', this)">2. Agent Proposals (HITL)</button>
    <button class="tab-btn" onclick="showTab('doctor', this)">3. Doctor &amp; Sources</button>
    <button class="tab-btn" onclick="showTab('runs', this)">4. Run Console &amp; Audit</button>
  </div>

  <div id="tab-backlog" class="panel active">
    <table>
      <thead><tr><th>Group</th><th>Status</th><th>Service</th><th>Severity</th><th>Priority</th><th>Occurrences</th><th>Title</th></tr></thead>
      <tbody>{backlog_html}</tbody>
    </table>
  </div>

  <div id="tab-proposals" class="panel">{proposals_html}</div>

  <div id="tab-doctor" class="panel">
    <h3>Ingress Connectors</h3>
    <table><thead><tr><th>Source</th><th>Type</th><th>Status</th><th>Errors</th><th>Last Poll</th><th>Last Error</th></tr></thead><tbody>{src_rows}</tbody></table>
    <h3>Deduplication Rules</h3>
    <table><thead><tr><th>Rule</th><th>Name</th><th>Status</th><th>Collisions</th><th>Shadow Hits</th><th>Spec</th></tr></thead><tbody>{rule_rows}</tbody></table>
  </div>

  <div id="tab-runs" class="panel">
    <table><thead><tr><th>Inbox ID</th><th>Group</th><th>Tier</th><th>Executor</th><th>Status</th><th>Cost</th><th>Summary / Ref</th></tr></thead><tbody>{run_rows}</tbody></table>
  </div>

<script>
const NGP_TOKEN = {token_js};
function showTab(name, btn) {{
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-' + name).classList.add('active');
  btn.classList.add('active');
}}
async function apiPost(path, body) {{
  const r = await fetch(path, {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json', 'X-NGP-Token': NGP_TOKEN }},
    body: JSON.stringify(body || {{}})
  }});
  if (!r.ok) {{ alert('Request failed: ' + r.status); return null; }}
  return await r.json();
}}
async function decideProposal(pid, decision) {{
  const ov = document.getElementById('ov-' + pid)?.value || '';
  const rs = document.getElementById('rs-' + pid)?.value || '';
  const res = await apiPost('/api/proposals/' + pid + '/decide', {{ decision, override_value: ov, reason: rs }});
  if (res) location.reload();
}}
async function runDoctor() {{
  const res = await apiPost('/api/doctor/run', {{}});
  if (res) {{ alert('Doctor status: ' + res.status + ' (findings=' + res.findings_count + ')'); location.reload(); }}
}}
async function toggleKillSwitch(action) {{
  const res = await apiPost('/api/daemon/kill-switch', {{ action, reason: 'Dashboard button' }});
  if (res) location.reload();
}}
</script>
</body>
</html>
"""


def export_static_dashboard(
    project_root: Optional[str] = None,
    output_path: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    target = output_path or os.path.join(root, ".ngpowers", "reports", "events_dashboard.html")
    safe_target = ensure_within_root(root, target, "static_dashboard_output")
    os.makedirs(os.path.dirname(safe_target), exist_ok=True)
    snap = collect_dashboard_snapshot(root, db_path=db_path)
    html_text = render_dashboard_html(snap, api_token="", is_static=True)
    with open(safe_target, "w", encoding="utf-8") as f:
        f.write(html_text)
    return {"output_path": safe_target, "summary": snap["summary"]}


def create_dashboard_server(
    project_root: Optional[str] = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8788,
    db_path: Optional[str] = None,
    session_token: Optional[str] = None,
) -> Tuple[ThreadingHTTPServer, str, str]:
    """
    Creates the P4-hardened local dashboard HTTP server:
    - Loopback-only binding (`127.0.0.1` / `localhost` / `::1`).
    - Random 256-bit session token required via `?token=`, cookie, or `X-NGP-Token`.
    - Strict `Host` validation (defeats DNS Rebinding) and `Origin` validation on POST (defeats CSRF).
    """
    if host.lower() not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"Refusing non-loopback dashboard bind: {host!r}")
    root = os.path.abspath(project_root or get_project_root())
    tok = session_token or secrets.token_hex(32)
    store = EventStore(project_root=root, db_path=db_path)
    doctor = EventDoctor(project_root=root, db_path=store.db_path)

    class _DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _allowed_hosts(self) -> set:
            actual_port = self.server.server_address[1]
            return {f"127.0.0.1:{actual_port}", f"localhost:{actual_port}", f"[::1]:{actual_port}"}

        def _check_host(self) -> bool:
            req_host = str(self.headers.get("Host") or "").strip().lower()
            return req_host in self._allowed_hosts()

        def _extract_cookie_token(self) -> str:
            raw_cookie = str(self.headers.get("Cookie") or "")
            for part in raw_cookie.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "ngp_dash_tok":
                    return v.strip()
            return ""

        def _is_authenticated(self, query_token: str = "") -> bool:
            hdr_tok = str(self.headers.get("X-NGP-Token") or "").strip()
            ck_tok = self._extract_cookie_token()
            for candidate in (hdr_tok, query_token, ck_tok):
                if candidate and hmac.compare_digest(candidate, tok):
                    return True
            return False

        def _check_origin(self) -> bool:
            origin = str(self.headers.get("Origin") or "").strip().lower()
            if not origin:
                return True
            actual_port = self.server.server_address[1]
            return origin in {f"http://127.0.0.1:{actual_port}", f"http://localhost:{actual_port}"}

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._check_host():
                self._send_json(403, {"error": "DNS rebinding blocked: invalid Host header"})
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            q_tok = (qs.get("token") or [""])[0]
            if not self._is_authenticated(q_tok):
                self._send_json(401, {"error": "Unauthorized: missing or invalid session token"})
                return

            if parsed.path == "/api/snapshot":
                self._send_json(200, collect_dashboard_snapshot(root, db_path=store.db_path))
                return

            if parsed.path in ("/", "/index.html"):
                snap = collect_dashboard_snapshot(root, db_path=store.db_path)
                body = render_dashboard_html(snap, api_token=tok, is_static=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Set-Cookie", f"ngp_dash_tok={tok}; HttpOnly; SameSite=Strict; Path=/")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self):
            if not self._check_host():
                self._send_json(403, {"error": "DNS rebinding blocked: invalid Host header"})
                return
            if not self._check_origin():
                self._send_json(403, {"error": "CSRF blocked: invalid Origin header"})
                return
            hdr_tok = str(self.headers.get("X-NGP-Token") or "").strip()
            if not hdr_tok or not hmac.compare_digest(hdr_tok, tok):
                self._send_json(401, {"error": "Unauthorized: X-NGP-Token header required for mutations"})
                return

            length = int(self.headers.get("Content-Length") or 0)
            if length > 256 * 1024:
                self._send_json(413, {"error": "Payload too large"})
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
            except ValueError:
                self._send_json(400, {"error": "Invalid JSON"})
                return

            parsed = urllib.parse.urlparse(self.path)
            if parsed.path.startswith("/api/proposals/") and parsed.path.endswith("/decide"):
                pid = parsed.path[len("/api/proposals/"):-len("/decide")].strip("/")
                try:
                    res = store.decide_proposal(
                        pid,
                        decision=str(body.get("decision", "")),
                        decided_by="dashboard-human",
                        override_value=str(body.get("override_value", "")),
                        reason=str(body.get("reason", "")),
                        rule_override=str(body.get("rule_override", "")),
                    )
                    self._send_json(200, {"status": "ok", "proposal": res})
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if parsed.path == "/api/doctor/run":
                rep = doctor.run_all(include_release_visibility=True)
                self._send_json(200, rep)
                return

            if parsed.path == "/api/daemon/kill-switch":
                act = str(body.get("action", "revoke")).lower()
                if act == "restore":
                    res = restore_kill_switch("global", restored_by="dashboard-human", project_root=root, db_path=store.db_path)
                else:
                    res = revoke_kill_switch(
                        "global",
                        reason=str(body.get("reason") or "Triggered from dashboard"),
                        revoked_by="dashboard-human",
                        project_root=root,
                        db_path=store.db_path,
                    )
                self._send_json(200, res)
                return

            self._send_json(404, {"error": "Not found"})

    server = ThreadingHTTPServer((host, port), _DashboardHandler)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/?token={tok}"
    return server, url, tok


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Events Local Cockpit Dashboard")
    parser.add_argument("--dir", dest="project_root", default=None)
    parser.add_argument("--port", type=int, default=0, help="Port (0 -> from config or 8788)")
    parser.add_argument("--static", action="store_true", help="Export static HTML snapshot and exit")
    parser.add_argument("--output", default=None, help="Output path for --static HTML")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    root = os.path.abspath(args.project_root or get_project_root())
    if args.static:
        res = export_static_dashboard(root, output_path=args.output)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[Events Dashboard] Static HTML exported to: {res['output_path']}")
        return

    cfg = get_events_config(root)
    daemon_cfg = cfg.get("daemon") or {}
    host = str(daemon_cfg.get("dashboard_host", "127.0.0.1"))
    port = args.port or int(daemon_cfg.get("dashboard_port", 8788))
    server, url, _tok = create_dashboard_server(root, host=host, port=port)
    print(f"[Events Dashboard] Listening on {url}")
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
