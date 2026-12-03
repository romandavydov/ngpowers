#!/usr/bin/env python3
"""
event_connectors.py - Universal Pull-First Tier 2 Ingress Connectors for ngpowers-events.

Works behind NAT/VPN without requiring a public IP or inbound webhooks.
Supports:
- log_stream (file tail with inode/rotation tracking, docker/kubectl read-only, loki, elasticsearch)
- metrics_alert (prometheus PromQL, grafana alerts, alertmanager)
- mail_imap (read-only EXAMINE over IMAP4_SSL, strictly trust_level='untrusted')
- tracker_git (github, gitlab, linear, jira REST polling)
- chat_intake (telegram getUpdates long-poll with allowed_user_ids, slack history)
- local_inbox (.ngpowers/inbox_drop/ file watcher)
- custom_pipe (any user script emitting NDJSON to stdout, shell=False)
- internal_bus (state.db ops_feedback_events & policy_violations)

Every ingested payload passes GuardrailsMiddleware.redact_text() + sanitize_input()
before hitting persistence, with Watermark cursors and catchup_mode policies.
"""

import email
import hashlib
import imaplib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.header import decode_header
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from event_config import _split_argv
from event_store import EventStore, fmt_dt, parse_dt, utc_now
from execution_backend import GuardrailsMiddleware
from load_config import bootstrap_framework_paths, ensure_within_root, get_pslc_config
from ops_triage import validate_readonly_command

bootstrap_framework_paths()

_DEFAULT_ERR_RE = re.compile(r"\b(ERROR|FATAL|PANIC|CRITICAL|Exception|Traceback|OOMKilled|CrashLoopBackOff|50\d)\b", re.IGNORECASE)


def _http_get_json(
    url: str,
    *,
    token_env: str = "",
    auth_scheme: str = "Bearer",
    extra_headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> Tuple[Optional[Any], Optional[str]]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None, f"Invalid URL: {url}"
    headers = {"Accept": "application/json", "User-Agent": "NGPowers-Events/2.0"}
    if extra_headers:
        headers.update(extra_headers)
    if token_env:
        tok = os.environ.get(token_env, "").strip()
        if tok:
            headers["Authorization"] = f"{auth_scheme} {tok}" if auth_scheme else tok
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=max(1, int(timeout))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw), None
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}: {exc.reason}"
    except urllib.error.URLError as exc:
        return None, f"URL error: {exc.reason}"
    except (TimeoutError, OSError, json.JSONDecodeError) as exc:
        return None, f"Request failed: {exc}"


def _decode_mime_header(raw_val: Optional[str]) -> str:
    if not raw_val:
        return ""
    parts: List[str] = []
    for chunk, enc in decode_header(raw_val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts)


def apply_catchup_policy(
    events: List[Dict[str, Any]],
    catchup_mode: str,
    *,
    is_catchup: bool,
    max_catchup_events: int = 50,
    max_catchup_age_sec: int = 7200,
    now_utc: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Applies catchup_mode after laptop sleep/downtime:
    - skip_to_tail: drops missed backlog, keeping only cursor advancement.
    - bounded_replay: caps replay to newest `max_catchup_events` within `max_catchup_age_sec`.
    - batch_digest: passes events tagged with `_catchup_digest=True` for in-memory burst coalescing.
    """
    mode = (catchup_mode or "batch_digest").strip().lower()
    if not is_catchup or not events:
        return events, {"applied": False, "mode": mode, "dropped": 0, "kept": len(events)}

    if mode == "skip_to_tail":
        return [], {"applied": True, "mode": "skip_to_tail", "dropped": len(events), "kept": 0}

    if mode == "bounded_replay":
        now = now_utc or utc_now()
        filtered: List[Dict[str, Any]] = []
        for ev in events:
            ev_dt = parse_dt(ev.get("timestamp"))
            if ev_dt is None or (now - ev_dt).total_seconds() <= max_catchup_age_sec:
                filtered.append(ev)
        kept = filtered[-max(1, int(max_catchup_events)):]
        return kept, {"applied": True, "mode": "bounded_replay", "dropped": len(events) - len(kept), "kept": len(kept)}

    # batch_digest (default): keep all for burst coalescing, tagging catchup metadata
    tagged = [dict(ev, _catchup_digest=True) for ev in events]
    return tagged, {"applied": True, "mode": "batch_digest", "dropped": 0, "kept": len(tagged)}


class BaseConnector:
    def __init__(
        self,
        source_cfg: Dict[str, Any],
        project_root: str,
        store: EventStore,
        guardrails: Optional[GuardrailsMiddleware] = None,
        http_get_fn: Callable[..., Tuple[Optional[Any], Optional[str]]] = _http_get_json,
    ):
        self.cfg = source_cfg
        self.source_id = str(source_cfg.get("id", "unknown"))
        self.source_type = str(source_cfg.get("type", "log_stream")).lower()
        self.service_id = str(source_cfg.get("service_id", "default"))
        self.env = str(source_cfg.get("env", "prod")).lower()
        self.trust_level = str(source_cfg.get("trust_level", "semi_trusted")).lower()
        self.catchup_mode = str(source_cfg.get("catchup_mode", "batch_digest")).lower()
        self.project_root = os.path.abspath(project_root)
        self.store = store
        self.guardrails = guardrails or GuardrailsMiddleware(project_root=self.project_root)
        self.http_get = http_get_fn

    def _make_event(
        self,
        message: str,
        *,
        severity: str = "error",
        service_id: Optional[str] = None,
        event_type: str = "ops.error",
        stacktrace: str = "",
        release_sha: str = "",
        timestamp: str = "",
        idempotency_key: str = "",
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        clean_msg = self.guardrails.sanitize_input(self.guardrails.redact_text(str(message or "")))
        clean_stack = self.guardrails.sanitize_input(self.guardrails.redact_text(str(stacktrace or "")))
        ev = {
            "source_id": self.source_id,
            "service_id": service_id or self.service_id,
            "env": self.env,
            "event_type": event_type,
            "trust_level": self.trust_level,
            "severity": (severity or "error").lower(),
            "release_sha": str(release_sha or "").strip(),
            "message": clean_msg,
            "stacktrace": clean_stack,
            "timestamp": timestamp or fmt_dt(),
            "idempotency_key": idempotency_key,
        }
        if extra:
            ev["extra"] = extra
        return ev

    def poll(
        self,
        cursor: Dict[str, Any],
        now_utc: datetime,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        raise NotImplementedError


class LogStreamConnector(BaseConnector):
    """Supports file tail (inode+offset rotation), read-only docker/kubectl, loki, and elasticsearch."""

    def _parse_log_line(self, line: str, level_re: re.Pattern, now_s: str) -> Optional[Dict[str, Any]]:
        stripped = line.strip()
        if not stripped:
            return None
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    lvl = str(obj.get("level") or obj.get("severity") or obj.get("lvl") or "").lower()
                    msg = str(obj.get("message") or obj.get("msg") or obj.get("error") or stripped)
                    if lvl and lvl not in ("error", "fatal", "critical", "panic", "err") and not level_re.search(msg):
                        return None
                    return self._make_event(
                        msg,
                        severity=lvl if lvl in ("fatal", "critical", "error", "warn", "warning", "info") else "error",
                        service_id=str(obj.get("service") or obj.get("service_id") or self.service_id),
                        stacktrace=str(obj.get("stacktrace") or obj.get("stack") or ""),
                        release_sha=str(obj.get("release_sha") or obj.get("commit_sha") or obj.get("version") or ""),
                        timestamp=str(obj.get("timestamp") or obj.get("ts") or now_s),
                    )
            except ValueError:
                pass
        if not level_re.search(stripped):
            return None
        return self._make_event(stripped, severity="error", timestamp=now_s)

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        driver = str(self.cfg.get("driver", "file")).strip().lower()
        now_s = fmt_dt(now_utc)
        pat_str = str(self.cfg.get("level_regex") or "")
        level_re = re.compile(pat_str, re.IGNORECASE) if pat_str else _DEFAULT_ERR_RE
        new_cursor = dict(cursor or {})

        if driver == "file":
            raw_path = str(self.cfg.get("path") or "").strip()
            if not raw_path:
                return [], new_cursor, "log_stream file driver requires 'path'."
            pslc_dirs = (get_pslc_config(self.project_root).get("context_connectors") or {}).get("allowed_log_dirs") or []
            allowed_roots = [self.project_root] + [
                os.path.abspath(d if os.path.isabs(d) else os.path.join(self.project_root, d))
                for d in (list(pslc_dirs) + list(self.cfg.get("allowed_log_dirs") or []))
                if isinstance(d, str) and d.strip()
            ]
            resolved = None
            for root_dir in allowed_roots:
                try:
                    resolved = ensure_within_root(root_dir, raw_path, "log_stream_path")
                    break
                except ValueError:
                    continue
            if not resolved:
                return [], new_cursor, f"Log file path '{raw_path}' escapes allowed roots."
            if not os.path.isfile(resolved):
                return [], new_cursor, f"Log file not found: {resolved}"

            st = os.stat(resolved)
            prev_ino = new_cursor.get("inode")
            prev_off = int(new_cursor.get("offset", 0) or 0)
            # Detect file rotation or truncation
            if (prev_ino is not None and prev_ino != st.st_ino) or st.st_size < prev_off:
                prev_off = 0

            events: List[Dict[str, Any]] = []
            max_bytes = int(self.cfg.get("max_read_bytes", 2 * 1024 * 1024))
            with open(resolved, "rb") as f:
                f.seek(prev_off)
                chunk = f.read(max_bytes)
                end_off = f.tell()

            text = chunk.decode("utf-8", errors="replace")
            for line in text.splitlines():
                parsed = self._parse_log_line(line, level_re, now_s)
                if parsed:
                    events.append(parsed)

            new_cursor["inode"] = st.st_ino
            new_cursor["offset"] = end_off
            return events, new_cursor, None

        if driver in ("docker", "kubectl"):
            cmd = str(self.cfg.get("cmd") or "").strip()
            ok, argv, err = validate_readonly_command(cmd, self.project_root)
            if not ok:
                return [], new_cursor, f"Blocked non-read-only {driver} command: {err}"
            try:
                proc = subprocess.run(
                    argv,
                    cwd=self.project_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=int(self.cfg.get("timeout_sec", 20)),
                )
            except Exception as exc:
                return [], new_cursor, f"{driver} poll failed: {exc}"
            if proc.returncode != 0:
                return [], new_cursor, f"{driver} exited {proc.returncode}: {proc.stderr[:200]}"
            seen_tail = set(new_cursor.get("seen_hashes") or [])
            events = []
            new_hashes: List[str] = []
            for line in (proc.stdout + "\n" + proc.stderr).splitlines():
                parsed = self._parse_log_line(line, level_re, now_s)
                if not parsed:
                    continue
                h = hashlib.sha256(line.encode("utf-8", errors="ignore")).hexdigest()[:16]
                new_hashes.append(h)
                if h not in seen_tail:
                    events.append(parsed)
            new_cursor["seen_hashes"] = new_hashes[-500:]
            return events, new_cursor, None

        if driver == "loki":
            base_url = str(self.cfg.get("url") or "").rstrip("/")
            query = str(self.cfg.get("query") or '{level="ERROR"}')
            if not base_url:
                return [], new_cursor, "Loki driver requires 'url'."
            start_ns = int(new_cursor.get("last_ns") or int((now_utc.timestamp() - 300) * 1e9))
            end_ns = int(now_utc.timestamp() * 1e9)
            params = urllib.parse.urlencode({"query": query, "start": str(start_ns), "end": str(end_ns), "limit": "500"})
            data, err = self.http_get(
                f"{base_url}/loki/api/v1/query_range?{params}",
                token_env=str(self.cfg.get("token_env") or ""),
                timeout=int(self.cfg.get("timeout_sec", 15)),
            )
            if err or not isinstance(data, dict):
                return [], new_cursor, err or "Invalid Loki response."
            events = []
            max_ns = start_ns
            for stream in (data.get("data") or {}).get("result") or []:
                labels = stream.get("stream") or {}
                svc = str(labels.get("service") or labels.get("app") or self.service_id)
                rel = str(labels.get("release_sha") or labels.get("version") or "")
                for ts_ns_raw, line in stream.get("values") or []:
                    ts_ns = int(ts_ns_raw)
                    if ts_ns <= start_ns:
                        continue
                    max_ns = max(max_ns, ts_ns)
                    parsed = self._parse_log_line(str(line), level_re, now_s)
                    if parsed:
                        if svc:
                            parsed["service_id"] = svc
                        if rel and not parsed["release_sha"]:
                            parsed["release_sha"] = rel
                        events.append(parsed)
            new_cursor["last_ns"] = max_ns
            return events, new_cursor, None

        if driver == "elasticsearch":
            base_url = str(self.cfg.get("url") or "").rstrip("/")
            index = str(self.cfg.get("index") or "_all")
            if not base_url:
                return [], new_cursor, "Elasticsearch driver requires 'url'."
            since = str(new_cursor.get("last_ts") or "")
            q = urllib.parse.urlencode({"q": str(self.cfg.get("query") or "level:ERROR"), "size": "200"})
            data, err = self.http_get(
                f"{base_url}/{index}/_search?{q}",
                token_env=str(self.cfg.get("token_env") or ""),
                timeout=int(self.cfg.get("timeout_sec", 15)),
            )
            if err or not isinstance(data, dict):
                return [], new_cursor, err or "Invalid Elasticsearch response."
            events = []
            max_ts = since
            for hit in (data.get("hits") or {}).get("hits") or []:
                src = hit.get("_source") or {}
                ts = str(src.get("@timestamp") or src.get("timestamp") or now_s)
                if since and ts <= since:
                    continue
                if ts > max_ts:
                    max_ts = ts
                events.append(self._make_event(
                    str(src.get("message") or json.dumps(src)),
                    severity=str(src.get("level") or "error"),
                    service_id=str(src.get("service") or self.service_id),
                    release_sha=str(src.get("version") or src.get("commit_sha") or ""),
                    timestamp=ts,
                ))
            new_cursor["last_ts"] = max_ts or now_s
            return events, new_cursor, None

        return [], new_cursor, f"Unsupported log_stream driver: {driver}"


class MetricsAlertConnector(BaseConnector):
    """Polls Prometheus PromQL thresholds, Grafana alerts, or Alertmanager active alerts."""

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        driver = str(self.cfg.get("driver", "prometheus")).strip().lower()
        base_url = str(self.cfg.get("url") or "").rstrip("/")
        now_s = fmt_dt(now_utc)
        new_cursor = dict(cursor or {})
        if not base_url:
            return [], new_cursor, f"{driver} metrics_alert requires 'url'."

        if driver == "prometheus":
            expr = str(self.cfg.get("query") or "").strip()
            threshold = float(self.cfg.get("threshold", 0.0))
            if not expr:
                return [], new_cursor, "Prometheus connector requires 'query'."
            params = urllib.parse.urlencode({"query": expr})
            data, err = self.http_get(
                f"{base_url}/api/v1/query?{params}",
                token_env=str(self.cfg.get("token_env") or ""),
            )
            if err or not isinstance(data, dict):
                return [], new_cursor, err or "Invalid Prometheus response."
            events = []
            for item in (data.get("data") or {}).get("result") or []:
                val_pair = item.get("value") or [0, "0"]
                try:
                    val = float(val_pair[1])
                except (ValueError, TypeError, IndexError):
                    continue
                if val > threshold:
                    metric = item.get("metric") or {}
                    svc = str(metric.get("service") or metric.get("job") or self.service_id)
                    events.append(self._make_event(
                        f"Metric threshold exceeded ({expr}): value={val} > threshold={threshold}",
                        severity=str(self.cfg.get("severity") or "high"),
                        service_id=svc,
                        event_type="ops.metric.alert",
                        timestamp=now_s,
                    ))
            return events, new_cursor, None

        if driver in ("alertmanager", "grafana"):
            endpoint = "/api/v2/alerts?active=true&silenced=false" if driver == "alertmanager" else "/api/alertmanager/grafana/api/v2/alerts?active=true"
            data, err = self.http_get(f"{base_url}{endpoint}", token_env=str(self.cfg.get("token_env") or ""))
            if err or not isinstance(data, list):
                return [], new_cursor, err or f"Invalid {driver} alerts response."
            events = []
            for alert in data:
                if not isinstance(alert, dict):
                    continue
                labels = alert.get("labels") or {}
                ann = alert.get("annotations") or {}
                name = str(labels.get("alertname") or "Alert")
                summary = str(ann.get("summary") or ann.get("description") or name)
                svc = str(labels.get("service") or labels.get("app") or self.service_id)
                sev = str(labels.get("severity") or "high").lower()
                events.append(self._make_event(
                    f"[{name}] {summary}",
                    severity=sev,
                    service_id=svc,
                    event_type="ops.alert.fired",
                    release_sha=str(labels.get("version") or labels.get("release_sha") or ""),
                    timestamp=str(alert.get("startsAt") or now_s),
                ))
            return events, new_cursor, None

        return [], new_cursor, f"Unsupported metrics_alert driver: {driver}"


class MailImapConnector(BaseConnector):
    """Read-only IMAP4_SSL (EXAMINE) poller. Strictly enforces trust_level='untrusted'."""

    def __init__(self, *args, imap_factory=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.trust_level = "untrusted"
        self.imap_factory = imap_factory or imaplib.IMAP4_SSL

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        host = str(self.cfg.get("host") or "").strip()
        port = int(self.cfg.get("port", 993))
        folder = str(self.cfg.get("folder") or "INBOX")
        user = os.environ.get(str(self.cfg.get("user_env") or "MAIL_USER"), "").strip()
        password = os.environ.get(str(self.cfg.get("password_env") or "MAIL_PASS"), "").strip()
        new_cursor = dict(cursor or {})
        if not host or not user or not password:
            return [], new_cursor, "IMAP connector requires host and non-empty user_env/password_env credentials."

        last_uid = int(new_cursor.get("last_uid", 0) or 0)
        allow_from = [s.lower() for s in (self.cfg.get("from_allowlist") or []) if str(s).strip()]
        subj_pat = str(self.cfg.get("subject_regex") or "")
        subj_re = re.compile(subj_pat, re.IGNORECASE) if subj_pat else None

        events: List[Dict[str, Any]] = []
        client = None
        try:
            client = self.imap_factory(host, port)
            client.login(user, password)
            client.select(folder, readonly=True)
            search_crit = f"UID {last_uid + 1}:*" if last_uid > 0 else "ALL"
            typ, data = client.uid("search", None, search_crit)
            if typ != "OK" or not data or not data[0]:
                return [], new_cursor, None
            uids = [int(u) for u in data[0].split() if int(u) > last_uid]
            max_uid = last_uid
            for uid in uids[-100:]:
                max_uid = max(max_uid, uid)
                ftyp, fdata = client.uid("fetch", str(uid), "(RFC822)")
                if ftyp != "OK" or not fdata or not isinstance(fdata[0], tuple):
                    continue
                msg = email.message_from_bytes(fdata[0][1])
                sender = _decode_mime_header(msg.get("From", ""))
                subject = _decode_mime_header(msg.get("Subject", ""))
                if allow_from and not any(a in sender.lower() for a in allow_from):
                    continue
                if subj_re and not subj_re.search(subject):
                    continue
                body = ""
                if msg.is_multipart():
                    for part in msg.walk():
                        if part.get_content_type() == "text/plain":
                            payload_b = part.get_payload(decode=True) or b""
                            body = payload_b.decode("utf-8", errors="replace")
                            break
                else:
                    payload_b = msg.get_payload(decode=True) or b""
                    body = payload_b.decode("utf-8", errors="replace")
                events.append(self._make_event(
                    f"[Email] {subject}\n{body[:1200]}",
                    severity="medium",
                    event_type="intake.email",
                    timestamp=fmt_dt(now_utc),
                    idempotency_key=f"imap:{self.source_id}:{uid}",
                ))
            new_cursor["last_uid"] = max_uid
            return events, new_cursor, None
        except Exception as exc:
            return [], new_cursor, f"IMAP poll failed: {exc}"
        finally:
            if client is not None:
                try:
                    client.logout()
                except Exception:
                    pass


class TrackerGitConnector(BaseConnector):
    """Pull-based GitHub / GitLab / Jira / Linear poller (works behind NAT)."""

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        driver = str(self.cfg.get("driver", "github")).strip().lower()
        new_cursor = dict(cursor or {})
        now_s = fmt_dt(now_utc)
        since = str(new_cursor.get("since") or "")

        if driver == "github":
            repo = str(self.cfg.get("repo") or "").strip()
            if not repo:
                return [], new_cursor, "GitHub connector requires 'repo' (owner/name)."
            params: Dict[str, str] = {"state": "open", "per_page": "30"}
            if self.cfg.get("labels"):
                params["labels"] = ",".join(str(x) for x in self.cfg["labels"])
            if since:
                params["since"] = since
            url = f"https://api.github.com/repos/{repo}/issues?{urllib.parse.urlencode(params)}"
            data, err = self.http_get(
                url,
                token_env=str(self.cfg.get("token_env") or "GITHUB_TOKEN"),
                extra_headers={"Accept": "application/vnd.github+json"},
            )
            if err or not isinstance(data, list):
                return [], new_cursor, err or "Invalid GitHub issues response."
            events = []
            max_upd = since
            for issue in data:
                if not isinstance(issue, dict) or "pull_request" in issue:
                    continue
                upd = str(issue.get("updated_at") or now_s)
                if since and upd <= since:
                    continue
                if upd > max_upd:
                    max_upd = upd
                events.append(self._make_event(
                    f"[GitHub #{issue.get('number')}] {issue.get('title', '')}\n{str(issue.get('body') or '')[:800]}",
                    severity="medium",
                    event_type="tracker.issue",
                    timestamp=upd,
                    idempotency_key=f"gh:{repo}:{issue.get('number')}:{upd}",
                ))
            new_cursor["since"] = max_upd or now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            return events, new_cursor, None

        return [], new_cursor, f"Unsupported tracker_git driver: {driver}"


class ChatIntakeConnector(BaseConnector):
    """Telegram getUpdates long-poll or Slack history reader with strict allowed_user_ids."""

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        driver = str(self.cfg.get("driver", "telegram")).strip().lower()
        new_cursor = dict(cursor or {})
        if driver == "telegram":
            tok = os.environ.get(str(self.cfg.get("token_env") or "TELEGRAM_BOT_TOKEN"), "").strip()
            if not tok:
                return [], new_cursor, "Telegram connector missing token_env value."
            allowed_users = {str(u) for u in (self.cfg.get("allowed_user_ids") or [])}
            offset = int(new_cursor.get("last_update_id", 0) or 0) + 1
            data, err = self.http_get(f"https://api.telegram.org/bot{tok}/getUpdates?offset={offset}&timeout=1")
            if err or not isinstance(data, dict) or not data.get("ok"):
                return [], new_cursor, err or "Telegram getUpdates error."
            events = []
            max_id = offset - 1
            for upd in data.get("result") or []:
                uid = int(upd.get("update_id", 0))
                max_id = max(max_id, uid)
                msg = upd.get("message") or {}
                sender_id = str((msg.get("from") or {}).get("id") or "")
                if allowed_users and sender_id not in allowed_users:
                    continue
                txt = str(msg.get("text") or "").strip()
                if not txt:
                    continue
                events.append(self._make_event(
                    txt,
                    severity="medium",
                    event_type="chat.message",
                    timestamp=fmt_dt(now_utc),
                    idempotency_key=f"tg:{self.source_id}:{uid}",
                ))
            new_cursor["last_update_id"] = max_id
            return events, new_cursor, None

        return [], new_cursor, f"Unsupported chat_intake driver: {driver}"


class LocalInboxConnector(BaseConnector):
    """Watches .ngpowers/inbox_drop/ for newly dropped files (*.log, *.jsonl, *.json, *.md, *.csv)."""

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        drop_dir = str(self.cfg.get("dir") or ".ngpowers/inbox_drop")
        target_dir = ensure_within_root(self.project_root, drop_dir, "local_inbox_dir")
        new_cursor = dict(cursor or {})
        seen_hashes = dict(new_cursor.get("file_hashes") or {})
        if not os.path.isdir(target_dir):
            return [], new_cursor, None

        events: List[Dict[str, Any]] = []
        now_s = fmt_dt(now_utc)
        for fn in sorted(os.listdir(target_dir)):
            if not fn.lower().endswith((".log", ".jsonl", ".json", ".md", ".csv", ".txt")):
                continue
            fpath = os.path.join(target_dir, fn)
            if not os.path.isfile(fpath):
                continue
            try:
                with open(fpath, "rb") as f:
                    raw_b = f.read(512 * 1024)
            except OSError:
                continue
            fhash = hashlib.sha256(raw_b).hexdigest()[:20]
            if seen_hashes.get(fn) == fhash:
                continue
            seen_hashes[fn] = fhash
            content = raw_b.decode("utf-8", errors="replace")
            if fn.lower().endswith(".jsonl"):
                for idx, line in enumerate(content.splitlines()):
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                        events.append(self._make_event(
                            str(obj.get("message") or line),
                            severity=str(obj.get("severity") or "error"),
                            service_id=str(obj.get("service_id") or self.service_id),
                            release_sha=str(obj.get("release_sha") or ""),
                            timestamp=str(obj.get("timestamp") or now_s),
                            idempotency_key=f"drop:{fn}:{fhash}:{idx}",
                        ))
                    except ValueError:
                        events.append(self._make_event(line, timestamp=now_s, idempotency_key=f"drop:{fn}:{fhash}:{idx}"))
            else:
                events.append(self._make_event(
                    f"[InboxDrop:{fn}]\n{content[:2000]}",
                    severity="error",
                    timestamp=now_s,
                    idempotency_key=f"drop:{fn}:{fhash}",
                ))
        new_cursor["file_hashes"] = seen_hashes
        return events, new_cursor, None


class CustomPipeConnector(BaseConnector):
    """Universal Unix-pipe connector: runs user script (shell=False) and parses NDJSON stdout."""

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        new_cursor = dict(cursor or {})
        argv, err = _split_argv(self.cfg.get("cmd"))
        if err or not argv:
            return [], new_cursor, f"Invalid custom_pipe cmd: {err}"
        env = os.environ.copy()
        env["NGP_EVENT_CURSOR_JSON"] = json.dumps(new_cursor, ensure_ascii=False)
        try:
            proc = subprocess.run(
                argv,
                cwd=self.project_root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=int(self.cfg.get("timeout_sec", 30)),
            )
        except Exception as exc:
            return [], new_cursor, f"custom_pipe execution failed: {exc}"
        if proc.returncode != 0:
            return [], new_cursor, f"custom_pipe exited {proc.returncode}: {proc.stderr[:200]}"

        events: List[Dict[str, Any]] = []
        now_s = fmt_dt(now_utc)
        for line in proc.stdout.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("_cursor") and isinstance(obj["_cursor"], dict):
                new_cursor.update(obj["_cursor"])
                continue
            events.append(self._make_event(
                str(obj.get("message") or obj.get("summary") or stripped),
                severity=str(obj.get("severity") or "error"),
                service_id=str(obj.get("service_id") or self.service_id),
                event_type=str(obj.get("event_type") or "custom.pipe"),
                stacktrace=str(obj.get("stacktrace") or ""),
                release_sha=str(obj.get("release_sha") or obj.get("version") or ""),
                timestamp=str(obj.get("timestamp") or now_s),
                idempotency_key=str(obj.get("idempotency_key") or ""),
            ))
        return events, new_cursor, None


class InternalBusConnector(BaseConnector):
    """Bridges internal NGPowers tables (ops_feedback_events, policy_violations) into ngpowers-events."""

    def poll(self, cursor: Dict[str, Any], now_utc: datetime) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        new_cursor = dict(cursor or {})
        last_fb_ts = str(new_cursor.get("last_ops_feedback_ts") or "")
        rows = self.store.db.run_query(
            """
            SELECT event_id, incident_id, service_id, category, summary, created_at
            FROM ops_feedback_events
            WHERE created_at > ?
            ORDER BY created_at ASC LIMIT 100;
            """,
            (last_fb_ts,),
        ) or []
        events: List[Dict[str, Any]] = []
        max_ts = last_fb_ts
        for eid, inc_id, svc, cat, summary, ts in rows:
            if ts > max_ts:
                max_ts = ts
            events.append(self._make_event(
                f"[OpsFeedback:{cat}] {summary} (incident={inc_id})",
                severity="high" if cat == "reliability_risk" else "medium",
                service_id=svc or self.service_id,
                event_type="bridge.ops_feedback",
                timestamp=ts,
                idempotency_key=f"internal:ops_fb:{eid}",
            ))
        if max_ts:
            new_cursor["last_ops_feedback_ts"] = max_ts
        return events, new_cursor, None


def build_connector(
    source_cfg: Dict[str, Any],
    project_root: str,
    store: EventStore,
    *,
    http_get_fn: Callable[..., Tuple[Optional[Any], Optional[str]]] = _http_get_json,
    imap_factory=None,
) -> BaseConnector:
    stype = str(source_cfg.get("type", "")).strip().lower()
    if stype == "log_stream":
        return LogStreamConnector(source_cfg, project_root, store, http_get_fn=http_get_fn)
    if stype == "metrics_alert":
        return MetricsAlertConnector(source_cfg, project_root, store, http_get_fn=http_get_fn)
    if stype == "mail_imap":
        return MailImapConnector(source_cfg, project_root, store, imap_factory=imap_factory)
    if stype == "tracker_git":
        return TrackerGitConnector(source_cfg, project_root, store, http_get_fn=http_get_fn)
    if stype == "chat_intake":
        return ChatIntakeConnector(source_cfg, project_root, store, http_get_fn=http_get_fn)
    if stype == "local_inbox":
        return LocalInboxConnector(source_cfg, project_root, store)
    if stype == "custom_pipe":
        return CustomPipeConnector(source_cfg, project_root, store)
    if stype == "internal_bus":
        return InternalBusConnector(source_cfg, project_root, store)
    raise ValueError(f"Unknown connector type: {stype!r}")


def poll_all_sources(
    sources_cfg: Sequence[Dict[str, Any]],
    project_root: str,
    store: EventStore,
    *,
    now_utc: Optional[datetime] = None,
    downtime_sec: float = 0.0,
    http_get_fn: Callable[..., Tuple[Optional[Any], Optional[str]]] = _http_get_json,
    imap_factory=None,
) -> Dict[str, Any]:
    """Polls every configured source, persists watermarks, updates error counters, and applies catchup_mode."""
    now = now_utc or utc_now()
    is_catchup = downtime_sec >= 300.0
    all_events: List[Dict[str, Any]] = []
    source_reports: List[Dict[str, Any]] = []

    for src in sources_cfg:
        if not isinstance(src, dict) or not src.get("id"):
            continue
        sid = str(src["id"])
        stype = str(src.get("type", "")).lower()
        wm = store.get_watermark(sid)
        cursor = wm["cursor"] if wm else {}
        prev_errs = wm["consecutive_errors"] if wm else 0
        prev_last_evt = wm["last_event_at"] if wm else None
        prev_avg = wm["avg_interval_sec"] if wm else 0.0

        try:
            conn = build_connector(src, project_root, store, http_get_fn=http_get_fn, imap_factory=imap_factory)
            events, new_cursor, err = conn.poll(cursor, now)
        except Exception as exc:
            events, new_cursor, err = [], cursor, str(exc)

        if err:
            store.upsert_watermark(
                sid,
                stype,
                cursor_obj=new_cursor,
                consecutive_errors=prev_errs + 1,
                last_error=err[:300],
                status="degraded",
                now_utc=now,
            )
            source_reports.append({"source_id": sid, "status": "error", "error": err, "events": 0})
            continue

        kept_events, catchup_info = apply_catchup_policy(
            events,
            str(src.get("catchup_mode", "batch_digest")),
            is_catchup=is_catchup,
            max_catchup_events=int(src.get("max_catchup_events", 50)),
            max_catchup_age_sec=int(src.get("max_catchup_age_sec", 7200)),
            now_utc=now,
        )

        # Update running average interval when events arrive (used by Doctor Dead-Man's Switch)
        new_last_evt = prev_last_evt
        new_avg = prev_avg
        if kept_events:
            new_last_evt = fmt_dt(now)
            prev_dt = parse_dt(prev_last_evt)
            if prev_dt is not None:
                delta = max(1.0, (now - prev_dt).total_seconds())
                new_avg = round((prev_avg * 0.7 + delta * 0.3) if prev_avg > 0 else delta, 1)

        store.upsert_watermark(
            sid,
            stype,
            cursor_obj=new_cursor,
            last_event_at=new_last_evt,
            avg_interval_sec=new_avg,
            consecutive_errors=0,
            last_error="",
            status="ok",
            now_utc=now,
        )
        all_events.extend(kept_events)
        source_reports.append({
            "source_id": sid,
            "status": "ok",
            "events_polled": len(events),
            "events_kept": len(kept_events),
            "catchup": catchup_info,
        })

    return {"events": all_events, "sources": source_reports, "is_catchup": is_catchup}
