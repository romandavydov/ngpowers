#!/usr/bin/env python3
"""
event_daemon.py - Tier 2 Local/Team Event Reconciliation Daemon with
Zero-Autostart Wakeup and Crash-Safe Reboot Self-Heal.

Key safety guarantees:
- NEVER modifies OS autostart (no Registry, Task Scheduler, launchd, or systemd writes).
- Distinguishes explicit manual `STOPPED` vs unexpected crash/reboot (`desired_state == 'RUNNING'`).
- 4-tuple lock `(pid, process_create_time, os_boot_id, heartbeat_at)` defeats PID-reuse stale lock bugs.
- `reconcile_after_crash()` checks SQLite integrity (auto-restore from daily backup if corrupt),
  recovers L1/L2 jobs, cleans stale `evt-*` worktree locks (never touching main checkout),
  and STRICTLY FORBIDS blind deploy retries on L4/L5 (`DEPLOY_INTERRUPTED_NEEDS_CHECK` + passive verify only).
- Reconciles pending `outbox_intents` to prevent duplicate PRs after power loss.
- Supports `shadow_mode` (P6), `quiet_hours`, `pause_on_battery`, `startup_grace_sec`, and `run-once`.
"""

import argparse
import ctypes
import hashlib
import hmac
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

from ngpowers.core.acp_gate import is_kill_switch_active, revoke_kill_switch
from ngpowers.events.config import ACTION_TIER_RANK, _split_argv, validate_events_config, validate_prod_verify_command
from ngpowers.events.connectors import poll_all_sources
from ngpowers.events.dedup import EventDeduplicator
from ngpowers.events.doctor import EventDoctor
from ngpowers.events.store import EventStore, fmt_dt, parse_dt, utc_now
from ngpowers.core.config import bootstrap_framework_paths, ensure_within_root, get_events_config, get_project_root
from ngpowers.core.policy_engine import append_audit_event

bootstrap_framework_paths()


# ----------------------------------------------------------------------
# Cross-platform 4-tuple Process / Boot Identity (Defeats PID Reuse)
# ----------------------------------------------------------------------
def get_os_boot_id() -> str:
    """Returns a boot-scoped identifier that changes across OS reboots."""
    if sys.platform.startswith("linux"):
        boot_path = "/proc/sys/kernel/random/boot_id"
        if os.path.isfile(boot_path):
            try:
                with open(boot_path, "r", encoding="utf-8") as f:
                    val = f.read().strip()
                if val:
                    return val
            except OSError:
                pass
    if sys.platform == "win32":
        try:
            k32 = ctypes.windll.kernel32
            k32.GetTickCount64.restype = ctypes.c_uint64
            uptime_sec = k32.GetTickCount64() / 1000.0
            # Bucket to 10-second granularity so minor clock jitter does not flip boot_id
            boot_epoch_bucket = int((time.time() - uptime_sec) // 10) * 10
            return f"win-boot-{boot_epoch_bucket}"
        except Exception:
            pass
    return f"host-{platform.node()}"


def get_process_create_time(pid: int) -> Optional[float]:
    """Returns process creation timestamp (seconds) if PID is alive, else None."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        try:
            k32 = ctypes.windll.kernel32
            handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return None
            try:
                exit_code = ctypes.c_ulong()
                if k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) and exit_code.value != STILL_ACTIVE:
                    return None

                class _FILETIME(ctypes.Structure):
                    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

                ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
                if not k32.GetProcessTimes(handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                    return None
                ft_val = (ct.dwHighDateTime << 32) | ct.dwLowDateTime
                # Convert Windows 100ns ticks since 1601-01-01 to Unix seconds
                return round((ft_val - 116444736000000000) / 10_000_000.0, 2)
            finally:
                k32.CloseHandle(handle)
        except Exception:
            return None

    # POSIX / Linux
    stat_path = f"/proc/{pid}/stat"
    if os.path.isfile(stat_path):
        try:
            with open(stat_path, "r", encoding="utf-8") as f:
                raw = f.read()
            rparen = raw.rfind(")")
            fields = raw[rparen + 2:].split()
            if len(fields) >= 20:
                return float(fields[19])
        except (OSError, ValueError):
            return None
    try:
        os.kill(pid, 0)
        return 1.0
    except OSError:
        return None


def kill_process_tree(pid: int) -> bool:
    """Terminates a child process and its descendants cross-platform."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            return True
        except Exception:
            return False
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
        return True
    except Exception:
        try:
            os.kill(pid, signal.SIGTERM)
            return True
        except OSError:
            return False


def is_on_battery() -> bool:
    """Best-effort check whether the host laptop is currently running on battery power."""
    if sys.platform == "win32":
        try:
            class _SYSTEM_POWER_STATUS(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_byte),
                    ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte),
                    ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong),
                ]

            sps = _SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                # ACLineStatus: 0 = Offline (battery), 1 = Online (AC), 255 = Unknown
                return sps.ACLineStatus == 0 and sps.BatteryFlag not in (128, 255)
        except Exception:
            return False
    elif sys.platform.startswith("linux"):
        ps_dir = "/sys/class/power_supply"
        if os.path.isdir(ps_dir):
            try:
                for entry in os.listdir(ps_dir):
                    st_file = os.path.join(ps_dir, entry, "status")
                    if os.path.isfile(st_file):
                        with open(st_file, "r", encoding="utf-8", errors="ignore") as f:
                            if f.read().strip().lower() == "discharging":
                                return True
            except OSError:
                return False
    return False


def is_in_quiet_hours(quiet_cfg: Dict[str, Any], now_utc: Optional[datetime] = None) -> bool:
    if not isinstance(quiet_cfg, dict) or not quiet_cfg.get("enabled", False):
        return False
    win = str(quiet_cfg.get("window") or "").strip()
    if "-" not in win:
        return False
    try:
        start_s, end_s = win.split("-", 1)
        sh, sm = [int(x) for x in start_s.split(":")]
        eh, em = [int(x) for x in end_s.split(":")]
    except ValueError:
        return False
    now = now_utc or utc_now()
    cur_min = now.hour * 60 + now.minute
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min <= end_min:
        return start_min <= cur_min < end_min
    # Overnight window e.g. 23:00-08:00
    return cur_min >= start_min or cur_min < end_min


def is_lock_alive(
    lock_data: Dict[str, Any],
    *,
    now_utc: Optional[datetime] = None,
    current_boot_id: Optional[str] = None,
    heartbeat_timeout_sec: int = 45,
    create_time_fn: Callable[[int], Optional[float]] = get_process_create_time,
) -> Tuple[bool, str]:
    """
    Validates a 4-tuple daemon lock `(pid, process_create_time, os_boot_id, heartbeat_at)`.
    Defeats PID-reuse false positives after reboot or crash.
    """
    if not isinstance(lock_data, dict):
        return False, "missing_lock"
    pid = int(lock_data.get("pid") or 0)
    if pid <= 0:
        return False, "invalid_pid"

    boot_now = current_boot_id or get_os_boot_id()
    lock_boot = str(lock_data.get("os_boot_id") or "")
    if lock_boot and lock_boot != boot_now:
        return False, f"os_boot_id_changed ({lock_boot} != {boot_now})"

    actual_ct = create_time_fn(pid)
    if actual_ct is None:
        return False, f"pid_not_running ({pid})"

    expected_ct = float(lock_data.get("process_create_time") or 0.0)
    if expected_ct > 1.0 and actual_ct > 1.0 and abs(actual_ct - expected_ct) > 2.5:
        return False, f"pid_reused_create_time_mismatch (expected={expected_ct}, actual={actual_ct})"

    hb_dt = parse_dt(lock_data.get("heartbeat_at"))
    now = now_utc or utc_now()
    if hb_dt is not None and (now - hb_dt).total_seconds() > max(15, int(heartbeat_timeout_sec)):
        return False, f"heartbeat_stale ({int((now - hb_dt).total_seconds())}s)"

    return True, "alive"


def print_service_template(target: str = "docker", project_root: str = ".") -> str:
    """Read-only template generator for 24/7 servers. NEVER modifies OS files or autostart."""
    abs_root = os.path.abspath(project_root)
    t = (target or "docker").strip().lower()
    if t == "systemd":
        return (
            "# Save manually to ~/.config/systemd/user/ngpowers-daemon.service if desired.\n"
            "# NGPowers never installs OS services automatically.\n"
            "[Unit]\n"
            "Description=NGPowers Event-Driven Reconciliation Daemon\n"
            "After=network-online.target\n\n"
            "[Service]\n"
            "Type=simple\n"
            f"WorkingDirectory={abs_root}\n"
            "ExecStart=ngpowers daemon start --foreground\n"
            "Restart=on-failure\n"
            "RestartSec=10\n\n"
            "[Install]\n"
            "WantedBy=default.target\n"
        )
    return (
        "# Optional docker-compose snippet for 24/7 server execution.\n"
        "# NGPowers never modifies OS autostart automatically.\n"
        "services:\n"
        "  ngpowers-daemon:\n"
        "    image: python:3.11-slim\n"
        "    working_dir: /workspace\n"
        "    command: [\"ngpowers\", \"daemon\", \"start\", \"--foreground\"]\n"
        "    restart: unless-stopped\n"
        "    volumes:\n"
        f"      - \"{abs_root}:/workspace\"\n"
    )


class EventDaemon:
    """Tier 2 Local/Team Event Daemon with Crash Recovery and Zero-Autostart Self-Heal."""

    def __init__(
        self,
        project_root: Optional[str] = None,
        db_path: Optional[str] = None,
        *,
        dispatch_fn: Optional[Callable[[Dict[str, Any], Dict[str, Any], bool], Dict[str, Any]]] = None,
        verify_cmd_runner: Optional[Callable[[Any], Tuple[bool, str]]] = None,
        external_claim_checker: Optional[Callable[[str], Optional[str]]] = None,
    ):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.ng_dir = os.path.join(self.project_root, ".ngpowers")
        os.makedirs(self.ng_dir, exist_ok=True)
        self.lock_path = os.path.join(self.ng_dir, "daemon.lock")
        self.stop_file = os.path.join(self.ng_dir, "STOP_DAEMON")
        self.db_path = db_path
        self.store = EventStore(project_root=self.project_root, db_path=db_path)
        self.dedup = EventDeduplicator(project_root=self.project_root, db_path=self.store.db_path)
        self.doctor = EventDoctor(project_root=self.project_root, db_path=self.store.db_path)
        self.instance_uuid = f"DMN-{uuid.uuid4().hex[:8].upper()}"
        self.dispatch_fn = dispatch_fn
        self.verify_cmd_runner = verify_cmd_runner or self._default_passive_verify_runner
        self.external_claim_checker = external_claim_checker
        self._stop_event = threading.Event()
        self._started_monotonic: Optional[float] = None
        self._last_doctor_dt: Optional[datetime] = None

    def _read_lock_file(self) -> Optional[Dict[str, Any]]:
        if not os.path.isfile(self.lock_path):
            return None
        try:
            with open(self.lock_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _write_lock_file(self, payload: Dict[str, Any]) -> None:
        tmp_p = self.lock_path + ".tmp"
        with open(tmp_p, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp_p, self.lock_path)

    def _remove_lock_file(self) -> None:
        try:
            if os.path.isfile(self.lock_path):
                os.remove(self.lock_path)
        except OSError:
            pass

    def _default_passive_verify_runner(self, verify_cmd: Any) -> Tuple[bool, str]:
        ok_valid, err_v = validate_prod_verify_command(verify_cmd)
        if not ok_valid:
            return False, f"Blocked unsafe verify_cmd: {err_v}"
        if isinstance(verify_cmd, str) and verify_cmd.strip().lower().startswith("http_get:"):
            import urllib.request
            url = verify_cmd.strip()[len("http_get:"):].strip()
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return (200 <= resp.status < 300), f"HTTP {resp.status}"
            except Exception as exc:
                return False, str(exc)
        from ngpowers.events.config import _split_argv
        argv, _ = _split_argv(verify_cmd)
        try:
            proc = subprocess.run(
                argv or [],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            return proc.returncode == 0, (proc.stdout or proc.stderr)[:200].strip()
        except Exception as exc:
            return False, str(exc)

    # ------------------------------------------------------------------
    # Crash-Safe Self-Heal Reconciliation
    # ------------------------------------------------------------------
    def _ensure_sqlite_integrity_or_restore(self) -> Dict[str, Any]:
        ok, detail = self.store.db.quick_check()
        if ok:
            return {"sqlite_ok": True, "restored_from": ""}
        backup_dir = os.path.join(os.path.dirname(self.store.db_path), "backups")
        candidates = sorted(
            [
                os.path.join(backup_dir, fn)
                for fn in (os.listdir(backup_dir) if os.path.isdir(backup_dir) else [])
                if fn.startswith("state_") and fn.endswith(".db.bak")
            ],
            reverse=True,
        )
        if not candidates:
            return {"sqlite_ok": False, "detail": detail, "restored_from": ""}
        corrupt_bak = self.store.db_path + ".corrupt.bak"
        try:
            shutil.copy2(self.store.db_path, corrupt_bak)
        except OSError:
            pass
        shutil.copy2(candidates[0], self.store.db_path)
        self.store = EventStore(project_root=self.project_root, db_path=self.store.db_path)
        self.dedup = EventDeduplicator(project_root=self.project_root, db_path=self.store.db_path)
        self.doctor = EventDoctor(project_root=self.project_root, db_path=self.store.db_path)
        return {"sqlite_ok": True, "restored_from": candidates[0], "corrupt_backup": corrupt_bak}

    def reconcile_after_crash(
        self,
        *,
        now_utc: Optional[datetime] = None,
        events_cfg: Optional[Dict[str, Any]] = None,
        current_boot_id: Optional[str] = None,
        create_time_fn: Callable[[int], Optional[float]] = get_process_create_time,
    ) -> Dict[str, Any]:
        """
        Idempotent crash-recovery sequence invoked on daemon startup / IDE wakeup:
        1. Verify SQLite integrity (auto-restore from latest backup if corrupt).
        2. Detect stale 4-tuple lock and compute downtime_sec.
        3. Recover interrupted RUNNING inbox jobs safely by action_tier (NEVER blind-retry L4/L5 deploy).
        4. Reconcile pending outbox_intents via External Claim Check to prevent duplicate PRs.
        5. Clean stale index.lock strictly inside .ngpowers/workspaces/evt-* (never main checkout).
        """
        now = now_utc or utc_now()
        cfg = events_cfg if events_cfg is not None else get_events_config(self.project_root)
        daemon_cfg = (cfg.get("daemon") or {}) if isinstance(cfg, dict) else {}
        hb_interval = int(daemon_cfg.get("heartbeat_interval_sec", 10))
        clean_retry_wt = bool(daemon_cfg.get("clean_retry_worktree", False))

        db_check = self._ensure_sqlite_integrity_or_restore()
        rt_state = self.store.get_daemon_state()
        lock_data = self._read_lock_file() or rt_state

        stale_lock_cleared = False
        stale_reason = ""
        if lock_data and int(lock_data.get("pid") or 0) > 0:
            alive, reason = is_lock_alive(
                lock_data,
                now_utc=now,
                current_boot_id=current_boot_id,
                heartbeat_timeout_sec=max(30, hb_interval * 3),
                create_time_fn=create_time_fn,
            )
            if not alive:
                self._remove_lock_file()
                stale_lock_cleared = True
                stale_reason = reason

        last_hb = parse_dt(rt_state.get("heartbeat_at"))
        downtime_sec = max(0.0, (now - last_hb).total_seconds()) if last_hb else 0.0

        # Build rule lookup for verify_cmd on interrupted deploys
        rule_map = {str(r.get("id")): r for r in (cfg.get("rules") or []) if isinstance(r, dict) and r.get("id")}

        # Recover interrupted RUNNING jobs owned by dead instances
        rows_running = self.store.db.run_query(
            """
            SELECT inbox_id, group_id, rule_id, action_tier, worktree_path, crash_retries, owner_instance_uuid
            FROM event_inbox
            WHERE status = 'RUNNING' AND owner_instance_uuid != ?;
            """,
            (self.instance_uuid,),
        ) or []

        recovered_l1_l2: List[str] = []
        recovered_l3: List[str] = []
        interrupted_deploys: List[Dict[str, Any]] = []
        cleaned_locks: List[str] = []
        ws_root = os.path.join(self.project_root, ".ngpowers", "workspaces")

        for inbox_id, gid, rid, tier, wt_path, crash_retries, _old_inst in rows_running:
            retries = int(crash_retries or 0)
            if tier in ("L1_register", "L2_analyze"):
                new_st = "QUEUED_RETRY" if retries < 2 else "FAILED_MAX_RETRIES"
                self.store.update_inbox_entry(
                    inbox_id,
                    status=new_st,
                    increment_crash_retries=True,
                    error_summary=f"Recovered after daemon crash/reboot ({stale_reason or 'interrupted'}).",
                    mark_finished=(new_st == "FAILED_MAX_RETRIES"),
                )
                recovered_l1_l2.append(inbox_id)

            elif tier == "L3_solve":
                # Clean stale git index.lock strictly inside .ngpowers/workspaces/evt-*
                if wt_path and os.path.isdir(wt_path):
                    try:
                        safe_wt = ensure_within_root(ws_root, wt_path, "reconcile_wt")
                        if os.path.basename(safe_wt).startswith("evt-"):
                            idx_lock = os.path.join(safe_wt, ".git", "index.lock")
                            if os.path.isfile(idx_lock):
                                os.remove(idx_lock)
                                cleaned_locks.append(idx_lock)
                    except (ValueError, OSError):
                        pass

                # Release stale capability locks for linked task if present
                grp = self.store.get_error_group(gid) if gid else None
                if grp and grp.get("linked_task_id"):
                    self.store.db.run_query(
                        "UPDATE change_capability_locks SET status = 'released' WHERE task_id = ? AND status = 'active';",
                        (grp["linked_task_id"],),
                        commit=True,
                    )

                new_st = "QUEUED_RETRY" if (clean_retry_wt and retries < 1) else "INTERRUPTED_NEEDS_REVIEW"
                self.store.update_inbox_entry(
                    inbox_id,
                    status=new_st,
                    increment_crash_retries=True,
                    error_summary="L3_solve interrupted by crash/reboot; capability locks released.",
                )
                recovered_l3.append(inbox_id)

            elif tier in ("L4_deploy_nonprod", "L5_deploy_prod"):
                # STRICT INVARIANT: NEVER blind-retry a deploy after power loss/crash!
                grp = self.store.get_error_group(gid) if gid else None
                svc = grp["service_id"] if grp else "unknown"
                rule_cfg = rule_map.get(rid, {})
                nested_dep = rule_cfg.get("deploy") if isinstance(rule_cfg.get("deploy"), dict) else {}
                verify_cmd = rule_cfg.get("verify_cmd") or nested_dep.get("verify_cmd")

                verify_ok, verify_detail = (False, "no verify_cmd configured")
                if verify_cmd:
                    verify_ok, verify_detail = self.verify_cmd_runner(verify_cmd)

                self.store.update_inbox_entry(
                    inbox_id,
                    status="DEPLOY_INTERRUPTED_NEEDS_CHECK",
                    increment_crash_retries=True,
                    error_summary=(
                        f"{tier} interrupted mid-deploy; NO blind retry executed. "
                        f"Passive verify_cmd result: ok={verify_ok} ({verify_detail})."
                    ),
                    mark_finished=True,
                )
                # Lock further auto-deploys for this service via ACP Kill-Switch scoped to deploy:<svc>
                revoke_kill_switch(
                    scope=f"deploy:{svc}",
                    reason=f"{tier} interrupted during reboot/crash (inbox={inbox_id}); manual verification required.",
                    revoked_by="daemon-self-heal",
                    project_root=self.project_root,
                    db_path=self.store.db_path,
                )
                prop = self.store.create_proposal(
                    target_type="error_group",
                    target_id=gid or inbox_id,
                    recommended_action="verify_interrupted_deploy",
                    recommended_value="DEPLOY_INTERRUPTED_NEEDS_CHECK",
                    confidence=1.0,
                    rationale=(
                        f"P0 ALERT: {tier} for service '{svc}' was interrupted by reboot/crash. "
                        "Blind retry was strictly blocked; deploy scope locked via ACP Kill-Switch."
                    ),
                    evidence=[
                        f"inbox_id={inbox_id}, rule_id={rid}",
                        f"Passive verify_cmd ok={verify_ok}: {verify_detail}",
                    ],
                )
                interrupted_deploys.append({
                    "inbox_id": inbox_id,
                    "service_id": svc,
                    "tier": tier,
                    "passive_verify_ok": verify_ok,
                    "passive_verify_detail": verify_detail,
                    "proposal_id": prop["proposal_id"],
                })

        # Reconcile Transactional Outbox intents (prevents duplicate PRs after crash)
        reconciled_outbox: List[Dict[str, Any]] = []
        for intent in self.store.list_pending_outbox_intents():
            ext_ref = None
            if self.external_claim_checker and intent["strict_fp"]:
                try:
                    ext_ref = self.external_claim_checker(intent["strict_fp"])
                except Exception:
                    ext_ref = None
            if ext_ref:
                self.store.update_outbox_intent(intent["intent_id"], "COMMITTED", external_ref=ext_ref)
                if intent["inbox_id"] and intent["intent_type"] == "draft_pr":
                    self.store.update_inbox_entry(intent["inbox_id"], pr_url=ext_ref, status="DONE", mark_finished=True)
                reconciled_outbox.append({"intent_id": intent["intent_id"], "resolution": "dedup_existing", "external_ref": ext_ref})
            else:
                self.store.update_outbox_intent(intent["intent_id"], "INTERRUPTED")
                reconciled_outbox.append({"intent_id": intent["intent_id"], "resolution": "marked_interrupted"})

        if stale_lock_cleared or recovered_l1_l2 or recovered_l3 or interrupted_deploys or reconciled_outbox:
            try:
                append_audit_event(
                    "daemon_crash_recovered",
                    {
                        "stale_reason": stale_reason,
                        "downtime_sec": round(downtime_sec, 1),
                        "recovered_l1_l2": len(recovered_l1_l2),
                        "recovered_l3": len(recovered_l3),
                        "interrupted_deploys": len(interrupted_deploys),
                        "reconciled_outbox": len(reconciled_outbox),
                    },
                    project_root=self.project_root,
                )
            except Exception:
                pass

        return {
            "sqlite": db_check,
            "stale_lock_cleared": stale_lock_cleared,
            "stale_reason": stale_reason,
            "downtime_sec": round(downtime_sec, 1),
            "recovered_l1_l2": recovered_l1_l2,
            "recovered_l3": recovered_l3,
            "interrupted_deploys": interrupted_deploys,
            "cleaned_worktree_locks": cleaned_locks,
            "reconciled_outbox": reconciled_outbox,
        }

    # ------------------------------------------------------------------
    # Lock Acquire / Release & Zero-Autostart Wakeup
    # ------------------------------------------------------------------
    def acquire_lock(
        self,
        *,
        now_utc: Optional[datetime] = None,
        current_boot_id: Optional[str] = None,
        create_time_fn: Callable[[int], Optional[float]] = get_process_create_time,
    ) -> Tuple[bool, str]:
        now = now_utc or utc_now()
        existing = self._read_lock_file()
        if existing:
            alive, reason = is_lock_alive(
                existing,
                now_utc=now,
                current_boot_id=current_boot_id,
                create_time_fn=create_time_fn,
            )
            if alive and existing.get("instance_uuid") != self.instance_uuid:
                return False, f"Daemon already running (pid={existing.get('pid')}, instance={existing.get('instance_uuid')})."

        pid = os.getpid()
        ct = create_time_fn(pid) or time.time()
        boot = current_boot_id or get_os_boot_id()
        now_s = fmt_dt(now)
        payload = {
            "instance_uuid": self.instance_uuid,
            "pid": pid,
            "process_create_time": ct,
            "os_boot_id": boot,
            "heartbeat_at": now_s,
            "started_at": now_s,
        }
        self._write_lock_file(payload)
        self.store.update_daemon_state(
            desired_state="RUNNING",
            instance_uuid=self.instance_uuid,
            pid=pid,
            process_create_time=ct,
            os_boot_id=boot,
            heartbeat_at=now_s,
            started_at=now_s,
            stopped_reason="",
            now_utc=now,
        )
        return True, "acquired"

    def update_heartbeat(self, now_utc: Optional[datetime] = None) -> None:
        now = now_utc or utc_now()
        now_s = fmt_dt(now)
        cur = self._read_lock_file()
        if cur and cur.get("instance_uuid") == self.instance_uuid:
            cur["heartbeat_at"] = now_s
            self._write_lock_file(cur)
        self.store.update_daemon_state(heartbeat_at=now_s, now_utc=now)

    def stop_daemon(self, reason: str = "manual_stop") -> Dict[str, Any]:
        """Explicit user stop: sets desired_state='STOPPED' so auto_respawn_on_ide will NOT revive it."""
        now = utc_now()
        existing = self._read_lock_file()
        killed = False
        if existing:
            alive, _ = is_lock_alive(existing, now_utc=now)
            pid = int(existing.get("pid") or 0)
            if alive and pid != os.getpid():
                killed = kill_process_tree(pid)
        self._remove_lock_file()
        self.store.update_daemon_state(
            desired_state="STOPPED",
            pid=0,
            stopped_reason=reason,
            now_utc=now,
        )
        return {"status": "stopped", "desired_state": "STOPPED", "killed_running_process": killed, "reason": reason}

    def get_status(self, now_utc: Optional[datetime] = None) -> Dict[str, Any]:
        now = now_utc or utc_now()
        rt = self.store.get_daemon_state()
        lock = self._read_lock_file() or rt
        alive, reason = is_lock_alive(lock, now_utc=now)
        ks = is_kill_switch_active(project_root=self.project_root, db_path=self.store.db_path)
        stop_flag = os.path.isfile(self.stop_file)
        cfg = get_events_config(self.project_root)
        return {
            "enabled": bool(cfg.get("enabled", False)),
            "mode": str(cfg.get("mode", "off")),
            "shadow_mode": bool(cfg.get("shadow_mode", True)),
            "wake_policy": str((cfg.get("daemon") or {}).get("wake_policy", "auto_respawn_on_ide")),
            "desired_state": rt["desired_state"],
            "actual_state": "RUNNING" if alive else "STOPPED",
            "liveness_detail": reason,
            "needs_recovery": rt["desired_state"] == "RUNNING" and not alive,
            "pid": int(lock.get("pid") or 0) if alive else 0,
            "heartbeat_at": rt["heartbeat_at"],
            "kill_switch_active": bool(ks),
            "stop_file_present": stop_flag,
            "budget": self.store.get_budget_status(now_utc=now, events_cfg=cfg),
        }

    # ------------------------------------------------------------------
    # Single Deterministic Tick (`run_once`)
    # ------------------------------------------------------------------
    def _match_rule_for_group(self, grp: Dict[str, Any], rules: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for r in rules:
            if not isinstance(r, dict):
                continue
            m = r.get("match") if isinstance(r.get("match"), dict) else {}
            sevs = [str(s).lower() for s in (m.get("severity_in") or [])]
            if sevs and grp["severity"].lower() not in sevs:
                continue
            svcs = [str(s) for s in (m.get("service_in") or [])]
            if svcs and grp["service_id"] not in svcs:
                continue
            return r
        return rules[0] if rules else None

    def run_once(
        self,
        *,
        now_utc: Optional[datetime] = None,
        events_cfg: Optional[Dict[str, Any]] = None,
        http_get_fn=None,
        imap_factory=None,
        force_doctor: bool = False,
    ) -> Dict[str, Any]:
        """Executes one complete deterministic daemon cycle (reconcile -> poll -> dedup -> dispatch -> doctor -> backup/GC)."""
        now = now_utc or utc_now()
        cfg = events_cfg if events_cfg is not None else get_events_config(self.project_root)

        val_rep = validate_events_config(cfg, project_root=self.project_root)
        if not val_rep["valid"]:
            return {"status": "config_invalid", "errors": val_rep["errors"]}

        if os.path.isfile(self.stop_file):
            return {"status": "halted_by_stop_file", "stop_file": self.stop_file}

        ks = is_kill_switch_active(project_root=self.project_root, db_path=self.store.db_path)
        if ks:
            return {"status": "halted_by_kill_switch", "kill_switch": ks}

        daemon_cfg = cfg.get("daemon") or {}
        if bool(daemon_cfg.get("pause_on_battery", False)) and is_on_battery():
            return {"status": "paused_on_battery"}

        recovery = self.reconcile_after_crash(now_utc=now, events_cfg=cfg)
        if self._started_monotonic is None:
            self._started_monotonic = time.monotonic()
        startup_grace_sec = int(daemon_cfg.get("startup_grace_sec", 45))
        in_startup_grace = (time.monotonic() - self._started_monotonic) < startup_grace_sec

        # 1. Poll all sources with downtime-aware catchup
        poll_kwargs: Dict[str, Any] = {"now_utc": now, "downtime_sec": recovery["downtime_sec"]}
        if http_get_fn is not None:
            poll_kwargs["http_get_fn"] = http_get_fn
        if imap_factory is not None:
            poll_kwargs["imap_factory"] = imap_factory
        polled = poll_all_sources(cfg.get("sources") or [], self.project_root, self.store, **poll_kwargs)

        # 2. Deduplicate & apply Release/Rollback State Machine + Storm Breaker
        dedup_res = self.dedup.ingest_batch(polled["events"], now_utc=now, events_cfg=cfg)

        # 3. Dispatch priority groups respecting shadow_mode (P6), quiet_hours, and max_concurrent_jobs
        shadow_mode = bool(cfg.get("shadow_mode", True))
        quiet_cfg = daemon_cfg.get("quiet_hours") or {}
        in_quiet = is_in_quiet_hours(quiet_cfg, now_utc=now)
        quiet_max_tier = str(quiet_cfg.get("max_action_tier", "L3_solve"))
        max_jobs = max(1, int(daemon_cfg.get("max_concurrent_jobs", 2)))
        rules = cfg.get("rules") or []

        # Order triggered groups by priority_score descending (P1)
        ordered_triggers = sorted(
            dedup_res["triggered_groups"],
            key=lambda t: float((t.get("group") or {}).get("priority_score", 0.0)),
            reverse=True,
        )

        dispatched: List[Dict[str, Any]] = []
        for trig in ordered_triggers[:max_jobs]:
            grp = trig.get("group") or self.store.get_error_group(trig["group_id"])
            if not grp:
                continue
            rule = self._match_rule_for_group(grp, rules) or {"id": "default", "action_tier": "L1_register"}
            eff_tier = str(rule.get("action_tier", "L1_register"))
            if in_quiet and ACTION_TIER_RANK.get(eff_tier, 1) > ACTION_TIER_RANK.get(quiet_max_tier, 3):
                eff_tier = quiet_max_tier

            inbox_id = self.store.create_inbox_entry(
                group_id=grp["group_id"],
                rule_id=str(rule.get("id", "default")),
                action_tier=eff_tier,
                executor_used="shadow_simulator" if shadow_mode else str((cfg.get("executors") or {}).get("default", "deterministic")),
                shadow_simulated=shadow_mode,
                status="SHADOW_SIMULATED" if shadow_mode else "RUNNING",
                owner_instance_uuid=self.instance_uuid,
            )

            if shadow_mode:
                # P6: Shadow Mode performs 0 external mutations while populating dashboard & proposals
                self.store.create_proposal(
                    target_type="error_group",
                    target_id=grp["group_id"],
                    recommended_action=f"shadow_would_run:{eff_tier}",
                    recommended_value="AWAITING_REVIEW",
                    confidence=0.80,
                    rationale=f"[Shadow Mode] Would execute {eff_tier} for {grp['service_id']} ({grp['title'][:120]}).",
                    evidence=[f"rule_id={rule.get('id')}", f"occurrences={grp['occurrence_count']}", f"priority={grp['priority_score']}"],
                )
                self.store.update_inbox_entry(inbox_id, status="SHADOW_SIMULATED", mark_finished=True)
                dispatched.append({"inbox_id": inbox_id, "group_id": grp["group_id"], "tier": eff_tier, "shadow_mode": True})
            elif self.dispatch_fn is not None:
                res_d = self.dispatch_fn(grp, dict(rule, effective_action_tier=eff_tier, inbox_id=inbox_id), shadow_mode)
                dispatched.append({"inbox_id": inbox_id, "group_id": grp["group_id"], "tier": eff_tier, "result": res_d})
            else:
                from ngpowers.events.analyzer import EventActionExecutor
                raw_repro = rule.get("repro_cmd") or (cfg.get("executors") or {}).get("repro_cmd")
                repro_argv: Optional[List[str]] = None
                if raw_repro:
                    argv_r, err_r = _split_argv(raw_repro)
                    if not err_r and argv_r:
                        repro_argv = argv_r
                executor = EventActionExecutor(project_root=self.project_root, db_path=self.store.db_path)
                res_d = executor.execute_group(
                    grp,
                    dict(rule, effective_action_tier=eff_tier),
                    events_cfg=cfg,
                    inbox_id=inbox_id,
                    repro_cmd=repro_argv,
                )
                dispatched.append({"inbox_id": inbox_id, "group_id": grp["group_id"], "tier": eff_tier, "result": res_d})

        # 4. Episodic Doctor check
        doc_cfg = (cfg.get("dedup") or {}).get("doctor") or {}
        doc_interval_min = int(doc_cfg.get("interval_minutes", 60))
        doctor_report = None
        if force_doctor or (
            bool(doc_cfg.get("enabled", True))
            and (self._last_doctor_dt is None or (now - self._last_doctor_dt).total_seconds() >= doc_interval_min * 60)
        ):
            doctor_report = self.doctor.run_all(
                now_utc=now,
                events_cfg=cfg,
                startup_grace_active=in_startup_grace,
                include_release_visibility=False,
            )
            self._last_doctor_dt = now

        # 5. Daily SQLite online backup & retention GC
        ret_cfg = daemon_cfg.get("retention") or {}
        rt_state = self.store.get_daemon_state()
        last_bak = parse_dt(rt_state.get("last_backup_at"))
        backup_interval_hrs = int(ret_cfg.get("backup_interval_hours", 24))
        backup_res = None
        gc_res = None
        if last_bak is None or (now - last_bak).total_seconds() >= backup_interval_hrs * 3600:
            backup_res = self.store.db.backup_to_file(max_backups=int(ret_cfg.get("max_backups", 3)))
            gc_res = self.store.run_retention_gc(
                raw_payload_ttl_days=int(ret_cfg.get("raw_payload_ttl_days", 14)),
                worktree_ttl_hours=int(ret_cfg.get("worktree_ttl_hours", 48)),
                now_utc=now,
            )
            self.store.update_daemon_state(last_backup_at=fmt_dt(now), now_utc=now)

        return {
            "status": "ok",
            "shadow_mode": shadow_mode,
            "in_quiet_hours": in_quiet,
            "recovery": recovery,
            "polled_sources": len(polled["sources"]),
            "events_polled": len(polled["events"]),
            "dedup": dedup_res,
            "dispatched": dispatched,
            "doctor_status": doctor_report["status"] if doctor_report else "skipped",
            "backup": backup_res,
            "gc": gc_res,
        }


# ----------------------------------------------------------------------
# Zero-Autostart Opportunistic Wakeup Hook (called by MCP / Dashboard / CLI)
# ----------------------------------------------------------------------
def check_and_apply_wake_policy(
    project_root: Optional[str] = None,
    *,
    db_path: Optional[str] = None,
    trigger: str = "ide",
    now_utc: Optional[datetime] = None,
    spawn_fn: Optional[Callable[[str], int]] = None,
    read_only: bool = False,
) -> Dict[str, Any]:
    """
    Opportunistic self-heal when user opens IDE / Dashboard / CLI after reboot or crash.
    NEVER writes to OS autostart and ALWAYS respects manual `desired_state == 'STOPPED'`.
    """
    root = os.path.abspath(project_root or get_project_root())
    cfg = get_events_config(root)
    if not cfg.get("enabled", False) or str(cfg.get("mode", "off")).lower() != "daemon":
        return {"action": "noop", "reason": "daemon_mode_disabled"}

    daemon = EventDaemon(project_root=root, db_path=db_path)
    st = daemon.get_status(now_utc=now_utc)
    if st["kill_switch_active"] or st["stop_file_present"]:
        return {"action": "blocked", "reason": "kill_switch_or_stop_file"}
    if st["desired_state"] != "RUNNING":
        return {"action": "noop", "reason": f"desired_state={st['desired_state']}"}
    if st["actual_state"] == "RUNNING":
        return {"action": "already_running", "pid": st["pid"]}

    wake_policy = st["wake_policy"]
    if wake_policy == "manual":
        return {"action": "noop_manual", "reason": "wake_policy=manual"}

    if wake_policy == "notify_only":
        return {
            "action": "notify",
            "trigger": trigger,
            "message": (
                f"NGPowers Event Daemon was interrupted ({st['liveness_detail']}). "
                "Run `ngpowers daemon resume` to recover and process missed events."
            ),
        }

    if read_only:
        return {
            "action": "needs_respawn",
            "trigger": trigger,
            "message": (
                f"NGPowers Event Daemon was interrupted ({st['liveness_detail']}). "
                "It will auto-respawn on IDE/MCP startup, or run `ngpowers daemon resume` now."
            ),
        }

    # auto_respawn_on_ide (default): reconcile crash state and spawn detached daemon
    recovery = daemon.reconcile_after_crash(now_utc=now_utc, events_cfg=cfg)
    if spawn_fn is not None:
        new_pid = spawn_fn(root)
    else:
        cmd = [sys.executable, "-m", "ngpowers.events.daemon", "start", "--dir", root, "--foreground"]
        popen_kwargs: Dict[str, Any] = {
            "cwd": root,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
        new_pid = proc.pid

    return {
        "action": "respawned",
        "trigger": trigger,
        "pid": new_pid,
        "recovery": recovery,
        "message": (
            f"NGPowers Event Daemon self-healed after interruption "
            f"(downtime={recovery['downtime_sec']}s, pid={new_pid})."
        ),
    }


# ----------------------------------------------------------------------
# Optional Local Loopback Webhook Server (HMAC-SHA256, <= 1MB)
# ----------------------------------------------------------------------
def start_local_webhook_server(
    bind_addr: str,
    on_event_fn: Callable[[Dict[str, Any]], None],
    *,
    secret_env: str = "NGP_WEBHOOK_SECRET",
) -> ThreadingHTTPServer:
    host, _, port_s = bind_addr.partition(":")
    port = int(port_s or 8787)
    if host.lower() not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"Refusing non-loopback webhook bind: {bind_addr}")
    max_body = 1024 * 1024

    class _WebhookHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > max_body:
                self.send_response(413)
                self.end_headers()
                return
            raw = self.rfile.read(length)
            secret = os.environ.get(secret_env, "").strip()
            if secret:
                sig = str(self.headers.get("X-NGP-Signature") or "").strip()
                expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
                if not hmac.compare_digest(sig, expected):
                    self.send_response(403)
                    self.end_headers()
                    return
            try:
                payload = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                self.send_response(400)
                self.end_headers()
                return
            if isinstance(payload, dict):
                on_event_fn(payload)
            self.send_response(202)
            self.end_headers()
            self.wfile.write(b'{"status":"accepted"}')

    server = ThreadingHTTPServer((host, port), _WebhookHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Tier 2 Event Reconciliation Daemon")
    parser.add_argument("action", choices=["start", "stop", "resume", "status", "run-once", "print-service-template"])
    parser.add_argument("--dir", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--foreground", action="store_true", help="Run daemon loop in foreground")
    parser.add_argument("--target", choices=["docker", "systemd"], default="docker", help="Template target")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    root = os.path.abspath(args.project_root or get_project_root())

    if args.action == "print-service-template":
        print(print_service_template(args.target, root))
        return

    daemon = EventDaemon(project_root=root)

    if args.action == "status":
        res = daemon.get_status()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.action == "stop":
        res = daemon.stop_daemon(reason="cli_stop")
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.action == "run-once":
        res = daemon.run_once(force_doctor=True)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.action in ("start", "resume"):
        cfg = get_events_config(root)
        val = validate_events_config(cfg, project_root=root)
        if not val["valid"]:
            print(json.dumps(val, indent=2, ensure_ascii=False), file=sys.stderr)
            sys.exit(1)

        if not args.foreground:
            cmd = [sys.executable, "-m", "ngpowers.events.daemon", "start", "--dir", root, "--foreground"]
            popen_kwargs: Dict[str, Any] = {
                "cwd": root,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "stdin": subprocess.DEVNULL,
            }
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
            print(json.dumps({"status": "started_detached", "pid": proc.pid, "project_root": root}, indent=2))
            return

        # Foreground loop
        daemon.reconcile_after_crash(events_cfg=cfg)
        ok, lock_msg = daemon.acquire_lock()
        if not ok:
            print(json.dumps({"status": "already_running", "message": lock_msg}), file=sys.stderr)
            sys.exit(1)

        def _handle_sig(_sig, _frame):
            daemon._stop_event.set()

        signal.signal(signal.SIGINT, _handle_sig)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _handle_sig)

        poll_sec = max(5, int((cfg.get("daemon") or {}).get("poll_interval_sec", 30)))
        try:
            while not daemon._stop_event.is_set():
                if os.path.isfile(daemon.stop_file) or is_kill_switch_active(project_root=root, db_path=daemon.store.db_path):
                    break
                daemon.update_heartbeat()
                daemon.run_once(events_cfg=get_events_config(root))
                daemon._stop_event.wait(timeout=poll_sec)
        finally:
            daemon._remove_lock_file()


if __name__ == "__main__":
    main()
