#!/usr/bin/env python3
"""
event_dedup.py - Multi-tier deduplication, Log Template Mining, Burst Coalescing,
Reservoir Sampling, Global Storm Breaker, Upstream Deploy Noise Suppression (P2),
Release/Rollback-Aware State Machine (P3), and Anti-ReDoS Zero-Collision Dedup Rule Validator.
"""

import hashlib
import json
import os
import random
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from event_store import EventStore, fmt_dt, parse_dt, utc_now
from execution_backend import GuardrailsMiddleware
from load_config import bootstrap_framework_paths, get_events_config, get_project_root, load_config

bootstrap_framework_paths()

# Canonicalization patterns (order matters: structured tokens before raw numbers)
_RE_ISO_TS = re.compile(r"\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b")
_RE_SYSLOG_TS = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\b")
_RE_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_TRACE_KV = re.compile(
    r"\b(trace_id|trace|request_id|req_id|span_id|correlation_id|session_id|x-request-id)\s*[:=]\s*['\"]?[^\s,;'\"]+['\"]?",
    re.IGNORECASE,
)
_RE_IPV4_PORT = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b")
_RE_HEX = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{12,})\b")
_RE_DURATION = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ns|us|µs|ms|sec|secs|s|min|mins|m)\b", re.IGNORECASE)
_RE_SQL_IN = re.compile(r"\bIN\s*\([^)]{1,200}\)", re.IGNORECASE)
_RE_KV_ID = re.compile(
    r"\b([a-zA-Z_]*(?:_id|id|user|order|account|customer|shard|pod|container))\s*[:=]\s*['\"]?[A-Za-z0-9_.:-]{2,}['\"]?",
    re.IGNORECASE,
)
_RE_HTTP_STATUS_GUARD = re.compile(r"\b(HTTP(?:/\d\.\d)?\s+|status(?:_code)?\s*[:=]\s*)([1-5]\d{2})\b", re.IGNORECASE)
_RE_BARE_NUM = re.compile(r"\b\d{2,}(?:\.\d+)?\b")
_RE_WHITESPACE = re.compile(r"\s+")

# Stacktrace frame extraction (Python, Go, JS/TS, Java/C#)
_RE_PY_FRAME = re.compile(r'File\s+"([^"]+)",\s+line\s+\d+,\s+in\s+([^\s]+)')
_RE_GO_FRAME = re.compile(r"^\s*([^\s()]+\.go):\d+")
_RE_JS_FRAME = re.compile(r"at\s+(?:([^\s(]+)\s+\()?([^():\s]+\.(?:js|ts|tsx|jsx|mjs|cjs)):\d+:\d+\)?")
_RE_JVM_FRAME = re.compile(r"at\s+([A-Za-z0-9_.$]+)\(([^():\s]+\.(?:java|kt|cs)):\d+\)")
_LIB_FRAME_MARKERS = ("site-packages", "node_modules", "/usr/lib", "\\lib\\python", "runtime/", "<frozen ", "java.base/")

# Network / timeout symptoms eligible for Upstream Deploy Noise Suppression (P2)
_RE_UPSTREAM_NETWORK_SYMPTOM = re.compile(
    r"(?:connection\s+refused|timed?\s*out|deadline\s+exceeded|broken\s+pipe|connection\s+reset|"
    r"unexpected\s+eof|\beof\b|unavailable|bad\s+gateway|service\s+unavailable|gateway\s+timeout|"
    r"\b502\b|\b503\b|\b504\b|dial\s+tcp|upstream\s+connect)",
    re.IGNORECASE,
)

# Anti-ReDoS heuristic detector for nested quantifiers & backreferences
_RE_NESTED_QUANTIFIER = re.compile(r"\([^)]*(?:[+*]|\{\d+,?\d*\})[^)]*\)\s*(?:[+*?]|\{\d+,?\d*\})")
_RE_BACKREF = re.compile(r"\\[1-9]")
_RE_ONLY_WILDCARD = re.compile(r"^[\^]?(?:\.\*|\.\+|\\S\+|\\s\*|\[[^\]]+\][+*])+\$?$")
_CONTROL_STRINGS = (
    "database connection refused on primary replica",
    "null pointer exception in checkout handler",
    "invalid json payload received from partner webhook",
)

# Error class / type extractor
_RE_ERR_TYPE = re.compile(
    r"\b([A-Z][A-Za-z0-9_]*(?:Error|Exception|Panic|Timeout|Failure|Fault))\b"
)


def extract_error_type(message: str, stacktrace: str = "", explicit_type: str = "") -> str:
    if explicit_type and explicit_type.strip():
        return explicit_type.strip()[:80]
    for src in (message, stacktrace):
        m = _RE_ERR_TYPE.search(src or "")
        if m:
            return m.group(1)[:80]
    return "GenericError"


def extract_app_stack_frames(stacktrace: str, max_frames: int = 3) -> List[str]:
    """Extracts up to max_frames normalized application stack frames (skipping runtime/library frames)."""
    if not stacktrace:
        return []
    app_frames: List[str] = []
    fallback_frames: List[str] = []

    for line in str(stacktrace).splitlines():
        norm_frame = ""
        m = _RE_PY_FRAME.search(line)
        if m:
            path_norm = m.group(1).replace("\\", "/")
            norm_frame = f"{os.path.basename(path_norm)}:{m.group(2)}"
            is_lib = any(tok in path_norm.lower() for tok in _LIB_FRAME_MARKERS)
        else:
            m = _RE_GO_FRAME.search(line)
            if m:
                path_norm = m.group(1).replace("\\", "/")
                norm_frame = os.path.basename(path_norm)
                is_lib = any(tok in path_norm.lower() for tok in _LIB_FRAME_MARKERS)
            else:
                m = _RE_JS_FRAME.search(line)
                if m:
                    fn = m.group(1) or "anon"
                    path_norm = m.group(2).replace("\\", "/")
                    norm_frame = f"{os.path.basename(path_norm)}:{fn}"
                    is_lib = any(tok in path_norm.lower() for tok in _LIB_FRAME_MARKERS)
                else:
                    m = _RE_JVM_FRAME.search(line)
                    if m:
                        norm_frame = f"{m.group(2)}:{m.group(1).split('.')[-1]}"
                        is_lib = any(tok in m.group(1).lower() for tok in _LIB_FRAME_MARKERS)
                    else:
                        continue

        if norm_frame:
            if not is_lib:
                if norm_frame not in app_frames:
                    app_frames.append(norm_frame)
            elif norm_frame not in fallback_frames:
                fallback_frames.append(norm_frame)

    selected = app_frames[:max_frames] if app_frames else fallback_frames[:max_frames]
    return selected


def canonicalize_message(
    raw_message: str,
    active_rules: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    """Normalizes volatile tokens (timestamps, UUIDs, IPs, durations, IDs, SQL literals) into stable templates."""
    if not raw_message:
        return ""
    text = str(raw_message).strip()

    # Protect HTTP status codes before stripping bare numbers
    protected_codes: List[str] = []

    def _protect_http(m: re.Match) -> str:
        idx = len(protected_codes)
        protected_codes.append(m.group(0))
        return f"__HTTP_CODE_{idx}__"

    text = _RE_HTTP_STATUS_GUARD.sub(_protect_http, text)
    text = _RE_ISO_TS.sub("<TS>", text)
    text = _RE_SYSLOG_TS.sub("<TS>", text)
    text = _RE_UUID.sub("<UUID>", text)
    text = _RE_EMAIL.sub("<EMAIL>", text)
    text = _RE_TRACE_KV.sub(r"\1=<TRACE>", text)
    text = _RE_IPV4_PORT.sub("<IP>", text)
    text = _RE_HEX.sub("<HEX>", text)
    text = _RE_DURATION.sub("<DUR>", text)
    text = _RE_SQL_IN.sub("IN (<LIST>)", text)
    text = _RE_KV_ID.sub(r"\1=<ID>", text)
    text = _RE_BARE_NUM.sub("<NUM>", text)

    # Apply ACTIVE user/approved token_normalizer rules
    for rule in active_rules or ():
        if str(rule.get("rule_type", "")).lower() != "token_normalizer":
            continue
        spec = rule.get("pattern_spec") or {}
        pat = spec.get("pattern", "")
        repl = spec.get("replacement", "<NORM>")
        if not pat:
            continue
        try:
            text = re.sub(pat, repl, text)
        except re.error:
            continue

    for idx, original in enumerate(protected_codes):
        text = text.replace(f"__HTTP_CODE_{idx}__", original)

    text = _RE_WHITESPACE.sub(" ", text).strip()
    return text


def compute_fingerprints(
    service_id: str,
    env: str,
    error_type: str,
    frames: Sequence[str],
    canonical_msg: str,
) -> Tuple[str, str]:
    """Returns (strict_fp, coarse_fp) 24-hex-char hashes."""
    svc = (service_id or "default").strip().lower()
    e = (env or "prod").strip().lower()
    et = (error_type or "GenericError").strip()
    top3 = "|".join(frames[:3])
    top1 = frames[0] if frames else canonical_msg[:80].lower()

    strict_src = f"{svc}|{e}|{et}|{top3}|{canonical_msg[:240].lower()}"
    coarse_src = f"{svc}|{e}|{et}|{top1}"
    return (
        hashlib.sha256(strict_src.encode("utf-8")).hexdigest()[:24],
        hashlib.sha256(coarse_src.encode("utf-8")).hexdigest()[:24],
    )


def validate_regex_safety(pattern: str) -> Tuple[bool, str]:
    """Blocks ReDoS patterns (nested quantifiers, backreferences) and over-broad wildcards."""
    if not isinstance(pattern, str) or not pattern.strip():
        return False, "Empty regex pattern."
    pat = pattern.strip()
    if len(pat) > 256:
        return False, f"Regex pattern exceeds maximum length of 256 characters (got {len(pat)})."
    if _RE_NESTED_QUANTIFIER.search(pat):
        return False, "Potential ReDoS rejected: nested quantifiers (e.g., (a+)+ or (.*)*) are forbidden."
    if _RE_BACKREF.search(pat):
        return False, "Regex backreferences (\\1..\\9) are forbidden in dedup rules."
    if _RE_ONLY_WILDCARD.match(pat):
        return False, "Over-broad wildcard-only regex pattern is forbidden."
    try:
        compiled = re.compile(pat)
    except re.error as exc:
        return False, f"Invalid regex syntax: {exc}"

    if compiled.search(""):
        return False, "Regex pattern matches empty string and would over-normalize messages."

    # Over-broad check against neutral control messages
    swallowed = 0
    for ctrl in _CONTROL_STRINGS:
        m = compiled.search(ctrl)
        if m and (len(m.group(0)) / max(1, len(ctrl))) >= 0.70:
            swallowed += 1
    if swallowed >= 2:
        return False, "Over-broad regex rejected: matches >=70% of unrelated control messages."

    return True, ""


def _reservoir_add(
    existing_samples: List[Dict[str, Any]],
    new_samples: Sequence[Dict[str, Any]],
    total_seen_before: int,
    max_size: int = 20,
    rng: Optional[random.Random] = None,
) -> List[Dict[str, Any]]:
    """Deterministic-friendly Vitter Algorithm R reservoir sampling keeping first + representative samples."""
    cap = max(1, int(max_size))
    samples = list(existing_samples)
    gen = rng or random.Random(42 + total_seen_before)
    seen = max(len(samples), int(total_seen_before))

    for item in new_samples:
        seen += 1
        if len(samples) < cap:
            samples.append(item)
        else:
            # Always keep index 0 as the initial anchor sample; replace indices [1..cap-1]
            j = gen.randint(0, seen - 1)
            if 1 <= j < cap:
                samples[j] = item
    return samples


class EventDeduplicator:
    """
    Executes multi-tier deduplication, Storm Breaking, Upstream Deploy Noise Suppression (P2),
    Release/Rollback-Aware State Machine (P3), and Zero-Collision Dedup Rule validation.
    """

    def __init__(self, project_root: Optional[str] = None, db_path: Optional[str] = None):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.store = EventStore(project_root=self.project_root, db_path=db_path)
        self.guardrails = GuardrailsMiddleware(project_root=self.project_root)

    def _load_rules_by_status(self, statuses: Tuple[str, ...]) -> List[Dict[str, Any]]:
        placeholders = ",".join("?" for _ in statuses)
        rows = self.store.db.run_query(
            f"SELECT rule_id, name, origin, rule_type, pattern_spec_json, status FROM dedup_rules WHERE status IN ({placeholders});",  # nosec: parameterized '?' placeholders only
            statuses,
        ) or []
        out: List[Dict[str, Any]] = []
        for r in rows:
            try:
                spec = json.loads(r[4] or "{}")
            except Exception:
                spec = {}
            out.append({
                "rule_id": r[0],
                "name": r[1],
                "origin": r[2],
                "rule_type": r[3],
                "pattern_spec": spec,
                "status": r[5],
            })
        return out

    def _resolve_upstream_deps(self, service_id: str) -> List[str]:
        deps = set(self.store.get_service_upstream_deps(service_id))
        cfg = load_config(self.project_root)
        comps = cfg.get("components")
        if isinstance(comps, dict) and service_id in comps and isinstance(comps[service_id], dict):
            for d in comps[service_id].get("depends_on") or []:
                if str(d).strip():
                    deps.add(str(d).strip())
        return sorted(deps)

    def _find_recent_upstream_deploy(
        self,
        service_id: str,
        env: str,
        now_utc: datetime,
        window_sec: int,
    ) -> Optional[Dict[str, Any]]:
        upstreams = self._resolve_upstream_deps(service_id)
        if not upstreams:
            return None
        cutoff = fmt_dt(now_utc - timedelta(seconds=max(1, int(window_sec))))
        placeholders = ",".join("?" for _ in upstreams)
        row = self.store.db.run_query(
            f"""
            SELECT deployment_id, service_id, commit_sha, deployed_at
            FROM deployments
            WHERE service_id IN ({placeholders}) AND environment = ?
              AND status = 'succeeded' AND deployed_at >= ?
            ORDER BY deployed_at DESC LIMIT 1;
            """,
            (*upstreams, env.strip().lower(), cutoff),
            fetch_all=False,
        )
        if not row:
            return None
        return {"deployment_id": row[0], "upstream_service": row[1], "commit_sha": row[2] or "", "deployed_at": row[3]}

    def _check_global_storm(self, now_utc: datetime, window_sec: int, threshold: int) -> Tuple[bool, int]:
        cutoff = fmt_dt(now_utc - timedelta(seconds=max(10, int(window_sec))))
        row = self.store.db.run_query(
            """
            SELECT COUNT(*) FROM error_groups
            WHERE first_seen_at >= ? AND status NOT IN ('OUTAGE_META_INCIDENT', 'CORRELATED_UPSTREAM_DEPLOY');
            """,
            (cutoff,),
            fetch_all=False,
        )
        cnt = int(row[0]) if row else 0
        return cnt >= int(threshold), cnt

    def _sanitize_event(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        msg = self.guardrails.sanitize_input(self.guardrails.redact_text(str(raw.get("message") or raw.get("summary") or "")))
        stack = self.guardrails.sanitize_input(self.guardrails.redact_text(str(raw.get("stacktrace") or "")))
        return {
            "source_id": str(raw.get("source_id") or "manual").strip(),
            "service_id": str(raw.get("service_id") or "default").strip(),
            "env": str(raw.get("env") or "prod").strip().lower(),
            "event_type": str(raw.get("event_type") or "ops.error").strip(),
            "trust_level": str(raw.get("trust_level") or "semi_trusted").strip().lower(),
            "severity": str(raw.get("severity") or "error").strip().lower(),
            "release_sha": str(raw.get("release_sha") or raw.get("version") or "").strip(),
            "error_type": extract_error_type(msg, stack, str(raw.get("error_type") or "")),
            "message": msg,
            "stacktrace": stack,
            "actor": str(raw.get("actor") or "external").strip(),
            "chain_depth": int(raw.get("chain_depth") or 0),
            "correlation_id": str(raw.get("correlation_id") or "").strip(),
            "causation_id": str(raw.get("causation_id") or "").strip(),
            "timestamp": str(raw.get("timestamp") or ""),
            "idempotency_key": str(raw.get("idempotency_key") or "").strip(),
        }

    def ingest_batch(
        self,
        raw_events: Sequence[Dict[str, Any]],
        *,
        now_utc: Optional[datetime] = None,
        events_cfg: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Ingests a burst/batch of raw events with O(N) in-memory coalescing, template caching,
        upstream deploy suppression (P2), global storm breaker, and release/rollback state machine (P3).
        Returns compact summary with groups needing executor/agent attention.
        """
        now = now_utc or utc_now()
        now_s = fmt_dt(now)
        cfg = events_cfg if events_cfg is not None else get_events_config(self.project_root)
        dedup_cfg = cfg.get("dedup") if isinstance(cfg, dict) and isinstance(cfg.get("dedup"), dict) else {}
        doctor_cfg = dedup_cfg.get("doctor") if isinstance(dedup_cfg.get("doctor"), dict) else {}

        cooldown_sec = int(dedup_cfg.get("cooldown_sec", 900))
        storm_threshold = int(dedup_cfg.get("global_storm_threshold", 25))
        storm_window_sec = int(dedup_cfg.get("global_storm_window_sec", 300))
        upstream_win_sec = int(dedup_cfg.get("upstream_deploy_window_sec", 180))
        reservoir_cap = int(dedup_cfg.get("reservoir_sample_size", 20))
        grace_min = int(doctor_cfg.get("post_deploy_grace_minutes", 10))
        spike_mult = float(doctor_cfg.get("volume_spike_multiplier", 10.0))

        active_rules = self._load_rules_by_status(("ACTIVE",))
        shadow_rules = self._load_rules_by_status(("SHADOW",))

        # 1. In-memory burst coalescing with memoized template mining (fast even on 100,500 errors)
        buckets: Dict[str, Dict[str, Any]] = {}
        canon_cache: Dict[str, str] = {}
        shadow_hit_counts: Dict[str, int] = {}
        skipped_self_actor = 0
        skipped_depth = 0
        total_raw = 0

        for raw in raw_events:
            total_raw += 1
            ev = self._sanitize_event(raw)
            if ev["actor"].lower() in ("ngpowers-agent", "ngpowers-daemon", "self"):
                skipped_self_actor += 1
                continue
            if ev["chain_depth"] > 3:
                skipped_depth += 1
                continue

            raw_msg = ev["message"]
            if raw_msg in canon_cache:
                canon_msg = canon_cache[raw_msg]
            else:
                canon_msg = canonicalize_message(raw_msg, active_rules=active_rules)
                if len(canon_cache) < 4096:
                    canon_cache[raw_msg] = canon_msg

            # Shadow rule hit accounting without affecting fingerprint
            for sr in shadow_rules:
                pat = (sr.get("pattern_spec") or {}).get("pattern", "")
                if pat:
                    try:
                        if re.search(pat, raw_msg):
                            shadow_hit_counts[sr["rule_id"]] = shadow_hit_counts.get(sr["rule_id"], 0) + 1
                    except re.error:
                        pass

            frames = extract_app_stack_frames(ev["stacktrace"], max_frames=3)
            strict_fp, coarse_fp = compute_fingerprints(
                ev["service_id"], ev["env"], ev["error_type"], frames, canon_msg
            )

            sample_entry = {
                "ts": ev["timestamp"] or now_s,
                "release_sha": ev["release_sha"],
                "error_type": ev["error_type"],
                "top_frame": frames[0] if frames else "",
                "frames": frames,
                "message": raw_msg[:300],
            }

            bucket = buckets.get(strict_fp)
            if bucket is None:
                buckets[strict_fp] = {
                    "strict_fp": strict_fp,
                    "coarse_fp": coarse_fp,
                    "service_id": ev["service_id"],
                    "env": ev["env"],
                    "source_id": ev["source_id"],
                    "trust_level": ev["trust_level"],
                    "event_type": ev["event_type"],
                    "error_type": ev["error_type"],
                    "severity": ev["severity"],
                    "canonical_msg": canon_msg,
                    "release_shas": {ev["release_sha"]} if ev["release_sha"] else set(),
                    "latest_release_sha": ev["release_sha"],
                    "count": 1,
                    "samples": [sample_entry],
                    "raw_first": ev,
                }
            else:
                bucket["count"] += 1
                if ev["release_sha"]:
                    bucket["release_shas"].add(ev["release_sha"])
                    bucket["latest_release_sha"] = ev["release_sha"]
                if len(bucket["samples"]) < reservoir_cap:
                    bucket["samples"].append(sample_entry)
                elif bucket["count"] % max(2, bucket["count"] // reservoir_cap) == 0:
                    # Keep slot 0 anchor + refresh a later slot deterministically
                    slot = 1 + (bucket["count"] % max(1, reservoir_cap - 1))
                    if slot < len(bucket["samples"]):
                        bucket["samples"][slot] = sample_entry

        # Persist shadow rule hit increments
        for rid, hits in shadow_hit_counts.items():
            self.store.db.run_query(
                "UPDATE dedup_rules SET shadow_hits = shadow_hits + ?, updated_at = ? WHERE rule_id = ?;",
                (int(hits), now_s, rid),
                commit=True,
            )

        # 2. Process each coalesced bucket through P2, P3, State Machine & Storm Breaker
        triggered_groups: List[Dict[str, Any]] = []
        suppressed_groups: List[Dict[str, Any]] = []
        upstream_correlated: List[Dict[str, Any]] = []
        regressions: List[Dict[str, Any]] = []
        rolled_back_groups: List[Dict[str, Any]] = []

        for strict_fp, b in buckets.items():
            existing = self.store.get_error_group_by_fp(strict_fp)
            cnt = b["count"]
            latest_sha = b["latest_release_sha"]
            service_id = b["service_id"]
            env = b["env"]

            # P2: Upstream Deploy Noise Suppression for network/timeout symptoms
            if _RE_UPSTREAM_NETWORK_SYMPTOM.search(b["canonical_msg"]):
                up_dep = self._find_recent_upstream_deploy(service_id, env, now, upstream_win_sec)
                if up_dep:
                    samples = _reservoir_add(
                        existing["reservoir_samples"] if existing else [],
                        b["samples"],
                        existing["occurrence_count"] if existing else 0,
                        max_size=reservoir_cap,
                    )
                    grp = self.store.upsert_error_group(
                        strict_fp=strict_fp,
                        service_id=service_id,
                        coarse_fp=b["coarse_fp"],
                        title=f"{b['error_type']}: {b['canonical_msg'][:140]}",
                        severity=b["severity"],
                        status="CORRELATED_UPSTREAM_DEPLOY",
                        occurrence_delta=cnt,
                        reservoir_samples=samples,
                        now_utc=now,
                    )
                    if existing and existing["status"] == "NEW":
                        self.store.update_group_status(grp["group_id"], "CORRELATED_UPSTREAM_DEPLOY", now_utc=now)
                    upstream_correlated.append({
                        "group_id": grp["group_id"],
                        "service_id": service_id,
                        "upstream_deploy": up_dep,
                        "count": cnt,
                    })
                    self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                    continue

            # New group vs existing group state machine
            if existing is None:
                cooldown_until = fmt_dt(now + timedelta(seconds=cooldown_sec))
                grp = self.store.upsert_error_group(
                    strict_fp=strict_fp,
                    service_id=service_id,
                    coarse_fp=b["coarse_fp"],
                    title=f"{b['error_type']}: {b['canonical_msg'][:140]}",
                    severity=b["severity"],
                    status="NEW",
                    occurrence_delta=cnt,
                    reservoir_samples=b["samples"][:reservoir_cap],
                    cooldown_until=cooldown_until,
                    now_utc=now,
                )
                self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                triggered_groups.append({"group_id": grp["group_id"], "reason": "new_group", "count": cnt, "group": grp})
                continue

            # Existing group: update reservoir samples first
            merged_samples = _reservoir_add(
                existing["reservoir_samples"],
                b["samples"],
                existing["occurrence_count"],
                max_size=reservoir_cap,
            )
            status = existing["status"]
            fix_sha = existing["fix_commit_sha"]
            prod_dep_dt = parse_dt(existing["prod_deployed_at"])

            # P3: Check if linked fix commit was rolled back
            if fix_sha and self.store.is_commit_rolled_back(service_id, fix_sha, env):
                grp = self.store.upsert_error_group(
                    strict_fp=strict_fp,
                    service_id=service_id,
                    severity=b["severity"],
                    occurrence_delta=cnt,
                    reservoir_samples=merged_samples,
                    now_utc=now,
                )
                if status != "FIX_ROLLED_BACK":
                    grp = self.store.update_group_status(grp["group_id"], "FIX_ROLLED_BACK", now_utc=now) or grp
                rolled_back_groups.append({"group_id": grp["group_id"], "fix_commit_sha": fix_sha, "count": cnt})
                self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                continue

            # Release-Aware suppression: IN_PROGRESS or FIX_MERGED_PENDING_DEPLOY
            if status in ("IN_PROGRESS", "FIX_MERGED_PENDING_DEPLOY"):
                is_new_version = bool(fix_sha and latest_sha and latest_sha == fix_sha)
                if not is_new_version:
                    grp = self.store.upsert_error_group(
                        strict_fp=strict_fp,
                        service_id=service_id,
                        severity=b["severity"],
                        occurrence_delta=cnt,
                        suppressed_delta=cnt,
                        reservoir_samples=merged_samples,
                        now_utc=now,
                    )
                    suppressed_groups.append({
                        "group_id": grp["group_id"],
                        "reason": f"suppressed_{status.lower()}",
                        "count": cnt,
                    })
                    self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                    continue
                # Error occurred ON the exact fix_commit_sha -> immediate REGRESSION!
                grp = self.store.upsert_error_group(
                    strict_fp=strict_fp,
                    service_id=service_id,
                    severity=b["severity"],
                    occurrence_delta=cnt,
                    reservoir_samples=merged_samples,
                    is_spike=True,
                    now_utc=now,
                )
                grp = self.store.update_group_status(grp["group_id"], "REGRESSION", increment_flap=True, now_utc=now) or grp
                regressions.append({"group_id": grp["group_id"], "release_sha": latest_sha, "count": cnt})
                triggered_groups.append({"group_id": grp["group_id"], "reason": "regression_on_fix_sha", "count": cnt, "group": grp})
                self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                continue

            # Deployed / Resolved -> check if error comes from new release or past grace period
            if status in ("DEPLOYED_MONITORING", "DEPLOYED_AWAITING_NATURAL_TRAFFIC", "RESOLVED"):
                past_grace = prod_dep_dt is not None and now >= (prod_dep_dt + timedelta(minutes=grace_min))
                on_fix_sha = bool(fix_sha and latest_sha and latest_sha == fix_sha)
                on_old_sha = bool(fix_sha and latest_sha and latest_sha != fix_sha)

                if on_old_sha and not past_grace:
                    grp = self.store.upsert_error_group(
                        strict_fp=strict_fp,
                        service_id=service_id,
                        severity=b["severity"],
                        occurrence_delta=cnt,
                        suppressed_delta=cnt,
                        reservoir_samples=merged_samples,
                        now_utc=now,
                    )
                    suppressed_groups.append({"group_id": grp["group_id"], "reason": "draining_old_release", "count": cnt})
                    self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                    continue

                if on_fix_sha or past_grace or prod_dep_dt is None:
                    grp = self.store.upsert_error_group(
                        strict_fp=strict_fp,
                        service_id=service_id,
                        severity=b["severity"],
                        occurrence_delta=cnt,
                        reservoir_samples=merged_samples,
                        is_spike=True,
                        now_utc=now,
                    )
                    grp = self.store.update_group_status(grp["group_id"], "REGRESSION", increment_flap=True, now_utc=now) or grp
                    regressions.append({"group_id": grp["group_id"], "release_sha": latest_sha, "count": cnt})
                    triggered_groups.append({"group_id": grp["group_id"], "reason": "post_deploy_regression", "count": cnt, "group": grp})
                    self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                    continue

            # Human-paused / terminal-suppressed statuses never re-invoke LLM automatically
            if status in ("AWAITING_REVIEW", "FLAPPING", "IGNORED", "WONTFIX", "LINK_DUPLICATE", "FIX_ROLLED_BACK"):
                grp = self.store.upsert_error_group(
                    strict_fp=strict_fp,
                    service_id=service_id,
                    severity=b["severity"],
                    occurrence_delta=cnt,
                    reservoir_samples=merged_samples,
                    now_utc=now,
                )
                suppressed_groups.append({"group_id": grp["group_id"], "reason": f"status_{status.lower()}", "count": cnt})
                self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                continue

            # Open group cooldown + spike check
            cd_dt = parse_dt(existing["cooldown_until"])
            ema = float(existing["ema_rate_per_hour"] or 0.0)
            is_spike = ema > 0.0 and cnt >= (ema * spike_mult)
            if cd_dt is not None and now < cd_dt and not is_spike:
                grp = self.store.upsert_error_group(
                    strict_fp=strict_fp,
                    service_id=service_id,
                    severity=b["severity"],
                    occurrence_delta=cnt,
                    reservoir_samples=merged_samples,
                    now_utc=now,
                )
                suppressed_groups.append({"group_id": grp["group_id"], "reason": "cooldown_active", "count": cnt})
                self._record_coalesced_domain_event(b, grp["group_id"], now_s)
                continue

            next_cd = fmt_dt(now + timedelta(seconds=cooldown_sec))
            grp = self.store.upsert_error_group(
                strict_fp=strict_fp,
                service_id=service_id,
                severity=b["severity"],
                occurrence_delta=cnt,
                reservoir_samples=merged_samples,
                cooldown_until=next_cd,
                is_spike=is_spike,
                now_utc=now,
            )
            self._record_coalesced_domain_event(b, grp["group_id"], now_s)
            triggered_groups.append({
                "group_id": grp["group_id"],
                "reason": "volume_spike" if is_spike else "cooldown_expired",
                "count": cnt,
                "group": grp,
            })

        # 3. Global Storm Breaker (multi-fingerprint cascade collapse)
        storm_active, recent_new_count = self._check_global_storm(now, storm_window_sec, storm_threshold)
        storm_meta_group = None
        if storm_active and len(triggered_groups) > 0:
            affected_svcs = sorted({t["group"]["service_id"] for t in triggered_groups if t.get("group")})
            meta_fp = hashlib.sha256(
                f"OUTAGE_META|{now.strftime('%Y-%m-%d-%H')}|{'|'.join(affected_svcs[:10])}".encode("utf-8")
            ).hexdigest()[:24]
            storm_meta_group = self.store.upsert_error_group(
                strict_fp=meta_fp,
                service_id=affected_svcs[0] if affected_svcs else "platform",
                coarse_fp="OUTAGE_META",
                title=f"Global Outage Storm: {recent_new_count} distinct error groups in {storm_window_sec}s ({', '.join(affected_svcs[:5])})",
                severity="critical",
                status="OUTAGE_META_INCIDENT",
                occurrence_delta=len(triggered_groups),
                is_spike=True,
                now_utc=now,
            )
            # Collapse all individual triggers into the single meta-incident
            triggered_groups = [{
                "group_id": storm_meta_group["group_id"],
                "reason": "global_storm_breaker",
                "collapsed_groups": recent_new_count,
                "group": storm_meta_group,
            }]

        return {
            "raw_events_received": total_raw,
            "unique_buckets_in_batch": len(buckets),
            "compression_ratio": round(total_raw / max(1, len(buckets)), 2) if total_raw else 1.0,
            "skipped_self_actor": skipped_self_actor,
            "skipped_chain_depth": skipped_depth,
            "triggered_groups": triggered_groups,
            "suppressed_groups": suppressed_groups,
            "upstream_correlated": upstream_correlated,
            "regressions": regressions,
            "rolled_back_groups": rolled_back_groups,
            "global_storm_triggered": storm_active,
            "storm_meta_group_id": storm_meta_group["group_id"] if storm_meta_group else "",
        }

    def _record_coalesced_domain_event(self, bucket: Dict[str, Any], group_id: str, now_s: str) -> None:
        raw0 = bucket["raw_first"]
        idem = raw0["idempotency_key"] or hashlib.sha256(
            f"{bucket['source_id']}|{bucket['strict_fp']}|{now_s[:16]}|{bucket['count']}".encode("utf-8")
        ).hexdigest()[:24]
        self.store.insert_domain_event({
            "idempotency_key": idem,
            "source_id": bucket["source_id"],
            "service_id": bucket["service_id"],
            "event_type": bucket["event_type"],
            "trust_level": bucket["trust_level"],
            "severity": bucket["severity"],
            "release_sha": bucket["latest_release_sha"],
            "strict_fp": bucket["strict_fp"],
            "coarse_fp": bucket["coarse_fp"],
            "group_id": group_id,
            "correlation_id": raw0["correlation_id"],
            "causation_id": raw0["causation_id"],
            "chain_depth": raw0["chain_depth"],
            "actor": raw0["actor"],
            "payload_redacted": {
                "coalesced_count": bucket["count"],
                "canonical_msg": bucket["canonical_msg"][:300],
                "sample_message": raw0["message"][:300],
            },
            "created_at": now_s,
        })

    # ------------------------------------------------------------------
    # Safe Agent-Proposed Dedup Rule Validation (Anti-ReDoS + Zero-Collision)
    # ------------------------------------------------------------------
    def propose_dedup_rule(
        self,
        name: str,
        pattern: str,
        replacement: str = "<NORM>",
        *,
        origin: str = "agent",
        rationale: str = "",
        expected_merge_group_ids: Optional[Sequence[str]] = None,
        target_group_id: str = "",
        confidence: float = 0.85,
    ) -> Dict[str, Any]:
        """
        Validates a candidate token_normalizer rule against ReDoS and historical collisions.
        - On ReDoS or unintentional historical collision (>0): stores as REJECTED and returns valid=False.
        - On clean pass (collision_count == 0): stores strictly in SHADOW and creates an agent_proposal
          requiring explicit human approval (human_approve_only).
        """
        rule_id = f"RULE-{uuid.uuid4().hex[:8].upper()}"
        now_s = fmt_dt()
        spec = {"pattern": pattern, "replacement": replacement}

        safe, safe_err = validate_regex_safety(pattern)
        if not safe:
            self.store.db.run_query(
                """
                INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status, collision_count, rolled_back_reason, created_at, updated_at)
                VALUES (?, ?, ?, 'token_normalizer', ?, 'REJECTED', -1, ?, ?, ?);
                """,
                (rule_id, name, origin, json.dumps(spec, ensure_ascii=False), safe_err, now_s, now_s),
                commit=True,
            )
            return {"accepted_for_shadow": False, "rule_id": rule_id, "status": "REJECTED", "reason": safe_err, "collision_count": 0}

        # Historical Zero-Collision Check over up to 1000 existing error groups
        expected_set = set(expected_merge_group_ids or [])
        active_rules = self._load_rules_by_status(("ACTIVE",))
        candidate_rule = {"rule_type": "token_normalizer", "pattern_spec": spec}
        combined_rules = list(active_rules) + [candidate_rule]

        rows = self.store.db.run_query(
            """
            SELECT group_id, service_id, strict_fp, title, reservoir_samples_json
            FROM error_groups
            WHERE status NOT IN ('OUTAGE_META_INCIDENT', 'LINK_DUPLICATE')
            ORDER BY last_seen_at DESC LIMIT 1000;
            """
        ) or []

        projected_fp_map: Dict[str, List[str]] = {}
        for gid, svc, orig_fp, title, samples_raw in rows:
            try:
                samples = json.loads(samples_raw or "[]")
            except Exception:
                samples = []
            sample0 = samples[0] if samples else {}
            msg = str(sample0.get("message") or title or "")
            frames = sample0.get("frames") or []
            err_t = str(sample0.get("error_type") or extract_error_type(msg))
            new_canon = canonicalize_message(msg, active_rules=combined_rules)
            new_fp, _ = compute_fingerprints(svc or "default", "prod", err_t, frames, new_canon)
            projected_fp_map.setdefault(new_fp, []).append(gid)

        unintended_collisions: List[List[str]] = []
        for gids in projected_fp_map.values():
            if len(gids) <= 1:
                continue
            # If every group in this bucket is in expected_merge_group_ids, that's the intended merge
            non_expected = [g for g in gids if g not in expected_set]
            if len(non_expected) > 1 or (len(non_expected) == 1 and len(gids) > len(non_expected) and len(expected_set) > 0 and not set(gids).issubset(expected_set)):
                unintended_collisions.append(gids)

        if unintended_collisions:
            reason = f"Historical collision check failed: {len(unintended_collisions)} unintended group merge(s): {unintended_collisions[:5]}"
            self.store.db.run_query(
                """
                INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status, collision_count, rolled_back_reason, created_at, updated_at)
                VALUES (?, ?, ?, 'token_normalizer', ?, 'REJECTED', ?, ?, ?, ?);
                """,
                (rule_id, name, origin, json.dumps(spec, ensure_ascii=False), len(unintended_collisions), reason, now_s, now_s),
                commit=True,
            )
            return {
                "accepted_for_shadow": False,
                "rule_id": rule_id,
                "status": "REJECTED",
                "reason": reason,
                "collision_count": len(unintended_collisions),
                "collisions": unintended_collisions[:5],
            }

        # Clean pass: store strictly in SHADOW and create human approval proposal
        self.store.db.run_query(
            """
            INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status, collision_count, created_at, updated_at)
            VALUES (?, ?, ?, 'token_normalizer', ?, 'SHADOW', 0, ?, ?);
            """,
            (rule_id, name, origin, json.dumps(spec, ensure_ascii=False), now_s, now_s),
            commit=True,
        )
        prop = self.store.create_proposal(
            target_type="dedup_rule",
            target_id=rule_id,
            recommended_action="activate_dedup_rule",
            recommended_value="ACTIVE",
            confidence=confidence,
            rationale=rationale or f"Proposed normalizer '{name}' ({pattern} -> {replacement}) passed ReDoS and 0-collision audit.",
            evidence=[
                f"Pattern: {pattern} -> {replacement}",
                f"Historical groups checked: {len(rows)}, unintended collisions: 0",
            ] + ([f"Related group: {target_group_id}"] if target_group_id else []),
            blast_radius={"checked_groups": len(rows), "collision_count": 0},
            companion_rule_id=rule_id,
        )
        self.store.db.run_query(
            "UPDATE dedup_rules SET proposed_by_proposal_id = ? WHERE rule_id = ?;",
            (prop["proposal_id"], rule_id),
            commit=True,
        )
        return {
            "accepted_for_shadow": True,
            "rule_id": rule_id,
            "proposal_id": prop["proposal_id"],
            "status": "SHADOW",
            "collision_count": 0,
            "checked_groups": len(rows),
        }
