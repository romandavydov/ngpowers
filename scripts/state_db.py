#!/usr/bin/env python3
import os
import re
import sys
import difflib
import sqlite3
import json
import argparse
from datetime import datetime, timezone
from typing import Optional

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import (
    ensure_within_root,
    get_project_root,
    resolve_project_root_from_db,
    validate_safe_identifier,
)

INACTIVE_TASK_STATUSES = ("completed", "archived", "closed", "merged", "cancelled")

PLANNING_TASK_STATUSES = ("backlog", "proposed", "approved", "planned", "draft")

NON_EXECUTION_TASK_STATUSES = INACTIVE_TASK_STATUSES + PLANNING_TASK_STATUSES

VALID_ITEM_TYPES = ("initiative", "epic", "task", "bug", "spike")

VALID_RELATION_TYPES = ("blocks", "depends_on", "relates_to", "duplicates")

VALID_TASK_STATUSES = (
    "backlog",
    "proposed",
    "approved",
    "planned",
    "draft",
    "active",
    "in_progress",
    "purpose_done",
    "design_done",
    "plan_done",
    "code_done",
    "in_review",
    "waiting_human",
    "verify_done",
    "blocked",
    "completed",
    "archived",
    "closed",
    "merged",
    "cancelled",
)

VALID_DISPATCH_HANDOFF_STATUSES = (
    "dispatched",
    "done",
    "pass",
    "fail",
    "blocked",
    "needs_contract_change",
    "inline_override",
)

VALID_VULNERABILITY_STATUSES = ("open", "mitigated", "false_positive")

VALID_EVENT_SOURCES = ("board_ui", "flow_engine", "external_sync", "cli", "system")

_PREFIX_TOKEN_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
_ITEM_ID_PREFIX_RE = re.compile(r"^([A-Z][A-Z0-9]{1,9})-(\d+)$")


def is_task_active(status) -> bool:
    """Return True when a task status denotes an active execution task (neither terminal nor planning)."""
    raw = str(status if status is not None else "active").strip().lower()
    norm = raw or "active"
    return norm not in NON_EXECUTION_TASK_STATUSES


def is_task_terminal(status) -> bool:
    """Return True when a task status denotes a terminal (completed/archived/closed/merged/cancelled) state."""
    raw = str(status if status is not None else "active").strip().lower()
    norm = raw or "active"
    return norm in INACTIVE_TASK_STATUSES


BASE_BRANCH_NAMES = frozenset({"", "main", "master", "develop", "dev", "trunk", "head"})
_UPPER_TASK_ID_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]*-\d+)(?![A-Za-z0-9])")
_CI_TASK_ID_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]*-\d+)(?![A-Za-z0-9])", re.IGNORECASE)


def extract_task_id_from_branch(branch_name):
    """Extract a canonical task ID (e.g. TASK-20) from a Git branch name, or return None."""
    if not isinstance(branch_name, str):
        return None
    cleaned = branch_name.strip()
    if cleaned.lower() in BASE_BRANCH_NAMES:
        return None
    upper_match = _UPPER_TASK_ID_RE.search(cleaned)
    if upper_match:
        return upper_match.group(1).upper()
    ci_match = _CI_TASK_ID_RE.search(cleaned)
    if ci_match:
        return ci_match.group(1).upper()
    return None


def resolve_db_path(db_arg=None, project_root=None):
    if db_arg:
        return os.path.abspath(db_arg)

    if not project_root:
        project_root = get_project_root()
    else:
        project_root = os.path.abspath(project_root)

    # If invoked inside an isolated worktree (.ngpowers/workspaces/<branch>), resolve to main repo DB
    norm_root = os.path.normpath(project_root)
    ws_marker = os.sep + ".ngpowers" + os.sep + "workspaces" + os.sep
    if ws_marker in (norm_root + os.sep):
        main_root = norm_root.split(os.sep + ".ngpowers" + os.sep + "workspaces")[0]
        if os.path.exists(os.path.join(main_root, ".ngpowers")) or os.path.exists(os.path.join(main_root, ".agents")):
            project_root = main_root

    # Robust namespace resolution (.ngpowers primary, .agents legacy fallback)
    if os.path.exists(os.path.join(project_root, ".ngpowers")):
        db_folder = ".ngpowers"
    elif os.path.exists(os.path.join(project_root, ".agents")):
        db_folder = ".agents"
    else:
        db_folder = ".ngpowers"

    return os.path.join(project_root, db_folder, "state.db")

class StateDB:
    def __init__(self, db_path):
        self.db_path = db_path
        self.conn = None
        self._context_depth = 0
        self.init_db()

    def connect(self):
        if self.conn is None:
            self.conn = sqlite3.connect(self.db_path, timeout=30.0)
            self.conn.execute("PRAGMA busy_timeout = 30000;")
            self.conn.execute("PRAGMA foreign_keys = ON;")

    def close(self, force: bool = False):
        if self._context_depth > 0 and not force:
            return
        if self.conn is not None:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            self.conn = None

    def __enter__(self):
        self._context_depth += 1
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._context_depth > 0:
            self._context_depth -= 1
        if self._context_depth == 0:
            self.close(force=True)
        return False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def init_db(self):
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
            
        self.connect()
        cursor = self.conn.cursor()
        cursor.execute("PRAGMA journal_mode = WAL;")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            branch_name TEXT,
            current_phase INTEGER DEFAULT 0,
            status TEXT DEFAULT 'active',
            track TEXT DEFAULT 'full',
            accountable_human TEXT DEFAULT '',
            owner_role TEXT DEFAULT '',
            sdd_spec_id TEXT DEFAULT '',
            effort_mode TEXT DEFAULT 'mixed',
            completed_tasks INTEGER DEFAULT 0,
            total_tasks INTEGER DEFAULT 0,
            item_type TEXT DEFAULT 'task',
            parent_id TEXT DEFAULT '',
            title TEXT DEFAULT '',
            service_id TEXT DEFAULT '',
            external_key TEXT DEFAULT '',
            wave INTEGER,
            spec_path TEXT DEFAULT '',
            backlog_item_id TEXT DEFAULT '',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            deployed_at DATETIME,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        # Idempotent schema migration for existing v1.0/v5.0 state.db databases
        existing_cols = {row[1] for row in cursor.execute("PRAGMA table_info(tasks);").fetchall()}
        migrations = [
            ("track", "TEXT DEFAULT 'full'"),
            ("accountable_human", "TEXT DEFAULT ''"),
            ("owner_role", "TEXT DEFAULT ''"),
            ("sdd_spec_id", "TEXT DEFAULT ''"),
            ("effort_mode", "TEXT DEFAULT 'mixed'"),
            ("completed_tasks", "INTEGER DEFAULT 0"),
            ("total_tasks", "INTEGER DEFAULT 0"),
            ("item_type", "TEXT DEFAULT 'task'"),
            ("parent_id", "TEXT DEFAULT ''"),
            ("title", "TEXT DEFAULT ''"),
            ("service_id", "TEXT DEFAULT ''"),
            ("external_key", "TEXT DEFAULT ''"),
            ("wave", "INTEGER"),
            ("spec_path", "TEXT DEFAULT ''"),
            ("backlog_item_id", "TEXT DEFAULT ''"),
            ("external_source", "TEXT DEFAULT ''"),
            ("external_synced_at", "DATETIME"),
            ("version", "INTEGER NOT NULL DEFAULT 1"),
            ("created_at", "DATETIME"),
            ("deployed_at", "DATETIME"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                cursor.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def};")

        cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_type_status ON tasks(item_type, status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_external_key ON tasks(external_key);")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            actor_source TEXT NOT NULL,
            from_status TEXT,
            to_status TEXT NOT NULL,
            payload_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL
        );""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_task_events_created ON task_events(created_at);")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS event_cursors (
            consumer_id TEXT PRIMARY KEY,
            last_event_id INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_relations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            relation_type TEXT NOT NULL DEFAULT 'depends_on',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source_id, target_id, relation_type),
            FOREIGN KEY(source_id) REFERENCES tasks(task_id) ON DELETE CASCADE,
            FOREIGN KEY(target_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS handoffs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            sender TEXT,
            recipient TEXT,
            action TEXT,
            payload TEXT,
            handoff_id TEXT DEFAULT '',
            run_id TEXT DEFAULT '',
            node_id TEXT DEFAULT '',
            stream TEXT DEFAULT '',
            role TEXT DEFAULT '',
            model_tier TEXT DEFAULT '',
            status TEXT DEFAULT 'logged',
            worktree_path TEXT DEFAULT '',
            commit_sha TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            completed_at DATETIME,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")
        existing_handoff_cols = {row[1] for row in cursor.execute("PRAGMA table_info(handoffs);").fetchall()}
        for col_name, col_def in (
            ("handoff_id", "TEXT DEFAULT ''"),
            ("run_id", "TEXT DEFAULT ''"),
            ("node_id", "TEXT DEFAULT ''"),
            ("stream", "TEXT DEFAULT ''"),
            ("role", "TEXT DEFAULT ''"),
            ("model_tier", "TEXT DEFAULT ''"),
            ("status", "TEXT DEFAULT 'logged'"),
            ("worktree_path", "TEXT DEFAULT ''"),
            ("commit_sha", "TEXT DEFAULT ''"),
            ("summary", "TEXT DEFAULT ''"),
            ("completed_at", "DATETIME"),
        ):
            if col_name not in existing_handoff_cols:
                cursor.execute(f"ALTER TABLE handoffs ADD COLUMN {col_name} {col_def};")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_handoffs_task_status ON handoffs(task_id, status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_handoffs_hid ON handoffs(handoff_id);")
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS defects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            file_path TEXT,
            line_number INTEGER,
            description TEXT,
            status TEXT DEFAULT 'open',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            resolved_at DATETIME,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS vulnerabilities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            severity TEXT,
            file_path TEXT,
            line_number INTEGER,
            description TEXT,
            status TEXT DEFAULT 'open',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            mitigated_at DATETIME,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_phase_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            phase INTEGER,
            entered_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            exited_at DATETIME,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS test_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT DEFAULT '',
            test_id TEXT NOT NULL,
            tier TEXT DEFAULT 'unit',
            status TEXT NOT NULL,
            duration_ms INTEGER DEFAULT 0,
            commit_sha TEXT DEFAULT '',
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_artifacts (
            task_id TEXT PRIMARY KEY,
            artifact_dir TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_id_sequences (
            prefix TEXT PRIMARY KEY,
            last_number INTEGER NOT NULL DEFAULT 0,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS episodic_memory (
            task_id TEXT PRIMARY KEY,
            objective TEXT DEFAULT '',
            facts TEXT DEFAULT '[]',
            hypotheses TEXT DEFAULT '[]',
            next_action TEXT DEFAULT '',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS change_capability_locks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            service TEXT DEFAULT '',
            capability TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            owner TEXT DEFAULT '',
            locked_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(service, capability, task_id)
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS flow_runs (
            run_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            flow_name TEXT NOT NULL,
            flow_version TEXT DEFAULT '2.0',
            current_node TEXT NOT NULL,
            status TEXT DEFAULT 'RUNNING',
            retries_json TEXT DEFAULT '{}',
            context_json TEXT DEFAULT '{}',
            started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS flow_node_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            node_id TEXT NOT NULL,
            node_type TEXT NOT NULL,
            actor TEXT DEFAULT 'agent',
            status TEXT NOT NULL,
            summary TEXT DEFAULT '',
            artifacts_json TEXT DEFAULT '{}',
            entered_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            exited_at DATETIME,
            FOREIGN KEY(run_id) REFERENCES flow_runs(run_id) ON DELETE CASCADE
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS risk_acceptances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            policy_id TEXT NOT NULL,
            task_id TEXT DEFAULT '',
            risk_owner TEXT NOT NULL,
            justification TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS policy_violations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            policy_id TEXT NOT NULL,
            task_id TEXT DEFAULT '',
            stage TEXT DEFAULT '',
            severity TEXT DEFAULT 'medium',
            resolution_fork TEXT DEFAULT 'open',
            details TEXT DEFAULT '',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            resolved_at DATETIME
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS acp_audit_log (
            action_id TEXT PRIMARY KEY,
            actor_role TEXT NOT NULL,
            action_name TEXT NOT NULL,
            target_resource TEXT NOT NULL,
            target_env TEXT NOT NULL,
            reversibility TEXT DEFAULT 'reversible',
            decision TEXT NOT NULL,
            approval_token TEXT DEFAULT '',
            approved_by TEXT DEFAULT '',
            rollback_plan TEXT DEFAULT '',
            post_verify_status TEXT DEFAULT 'pending',
            details_json TEXT DEFAULT '{}',
            service_tier TEXT DEFAULT 'tier2_standard',
            token_expires_at DATETIME,
            token_consumed_at DATETIME,
            rollback_status TEXT DEFAULT '',
            reasoning_summary TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS acp_kill_switch (
            scope TEXT PRIMARY KEY,
            revoked INTEGER DEFAULT 1,
            reason TEXT DEFAULT '',
            revoked_by TEXT DEFAULT 'human',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS service_catalog (
            service_id TEXT PRIMARY KEY,
            owner TEXT DEFAULT '',
            criticality TEXT DEFAULT 'medium',
            slo_json TEXT DEFAULT '{}',
            protected_processes_json TEXT DEFAULT '[]',
            runbook_refs_json TEXT DEFAULT '[]',
            rollback_plan_ref TEXT DEFAULT '',
            lifecycle_stage TEXT DEFAULT 'incubating',
            tier TEXT DEFAULT 'tier2_standard',
            upstream_deps_json TEXT DEFAULT '[]',
            downstream_consumers_json TEXT DEFAULT '[]',
            error_budget_policy_json TEXT DEFAULT '{}',
            observability_json TEXT DEFAULT '{}',
            dr_json TEXT DEFAULT '{}',
            orr_status TEXT DEFAULT 'pending',
            orr_score INTEGER DEFAULT 0,
            orr_checked_at DATETIME,
            sunset_plan_ref TEXT DEFAULT '',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS change_passports (
            passport_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            commit_sha TEXT DEFAULT '',
            changed_files_json TEXT DEFAULT '[]',
            delta_spec_path TEXT DEFAULT '',
            blast_radius_json TEXT DEFAULT '{}',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS change_assessments (
            assessment_id TEXT PRIMARY KEY,
            service_id TEXT NOT NULL,
            task_id TEXT DEFAULT '',
            target_env TEXT DEFAULT 'prod',
            risk_score INTEGER DEFAULT 0,
            risk_level TEXT DEFAULT 'LOW',
            recommended_mode TEXT DEFAULT 'AUTO_ALLOW',
            factors_json TEXT DEFAULT '[]',
            changed_files_json TEXT DEFAULT '[]',
            rollback_plan_ref TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS incidents (
            incident_id TEXT PRIMARY KEY,
            service_id TEXT NOT NULL,
            severity TEXT DEFAULT 'high',
            title TEXT DEFAULT '',
            root_cause TEXT DEFAULT '',
            suspected_passport_id TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            env TEXT DEFAULT 'prod',
            alert_source TEXT DEFAULT '',
            impact_summary TEXT DEFAULT '',
            timeline_json TEXT DEFAULT '[]',
            affected_files_json TEXT DEFAULT '[]',
            signatures_json TEXT DEFAULT '[]',
            problem_id TEXT DEFAULT '',
            mitigation_runbook_id TEXT DEFAULT '',
            postmortem_path TEXT DEFAULT '',
            postmortem_approved_at DATETIME,
            commander TEXT DEFAULT '',
            triaged_at DATETIME,
            mitigated_at DATETIME,
            closed_at DATETIME,
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            resolved_at DATETIME
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS problems (
            problem_id TEXT PRIMARY KEY,
            service_id TEXT NOT NULL,
            title TEXT NOT NULL,
            signature_hash TEXT DEFAULT '',
            root_cause_hypothesis TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            recurrence_count INTEGER DEFAULT 1,
            linked_incidents_json TEXT DEFAULT '[]',
            linked_pdlc_task_id TEXT DEFAULT '',
            workaround_runbook_id TEXT DEFAULT '',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            resolved_at DATETIME
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS ops_feedback_events (
            event_id TEXT PRIMARY KEY,
            incident_id TEXT DEFAULT '',
            service_id TEXT NOT NULL,
            category TEXT NOT NULL,
            affected_files_json TEXT DEFAULT '[]',
            generated_delta_path TEXT DEFAULT '',
            scenario_id TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            status TEXT DEFAULT 'open',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS knowledge_mesh_nodes (
            node_id TEXT PRIMARY KEY,
            node_type TEXT NOT NULL,
            service_id TEXT DEFAULT '',
            title TEXT NOT NULL,
            lineage_json TEXT DEFAULT '{}',
            review_sla_days INTEGER DEFAULT 30,
            last_reviewed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'active',
            file_path TEXT DEFAULT '',
            tags_json TEXT DEFAULT '[]',
            summary TEXT DEFAULT '',
            reviewed_by TEXT DEFAULT ''
        );""")

        # Idempotent column migrations for existing PSLC v1 state.db databases
        pslc_migrations = {
            "acp_audit_log": [
                ("service_tier", "TEXT DEFAULT 'tier2_standard'"),
                ("token_expires_at", "DATETIME"),
                ("token_consumed_at", "DATETIME"),
                ("rollback_status", "TEXT DEFAULT ''"),
                ("reasoning_summary", "TEXT DEFAULT ''"),
            ],
            "service_catalog": [
                ("lifecycle_stage", "TEXT DEFAULT 'incubating'"),
                ("tier", "TEXT DEFAULT 'tier2_standard'"),
                ("upstream_deps_json", "TEXT DEFAULT '[]'"),
                ("downstream_consumers_json", "TEXT DEFAULT '[]'"),
                ("error_budget_policy_json", "TEXT DEFAULT '{}'"),
                ("observability_json", "TEXT DEFAULT '{}'"),
                ("dr_json", "TEXT DEFAULT '{}'"),
                ("orr_status", "TEXT DEFAULT 'pending'"),
                ("orr_score", "INTEGER DEFAULT 0"),
                ("orr_checked_at", "DATETIME"),
                ("sunset_plan_ref", "TEXT DEFAULT ''"),
            ],
            "incidents": [
                ("env", "TEXT DEFAULT 'prod'"),
                ("alert_source", "TEXT DEFAULT ''"),
                ("impact_summary", "TEXT DEFAULT ''"),
                ("timeline_json", "TEXT DEFAULT '[]'"),
                ("affected_files_json", "TEXT DEFAULT '[]'"),
                ("signatures_json", "TEXT DEFAULT '[]'"),
                ("problem_id", "TEXT DEFAULT ''"),
                ("mitigation_runbook_id", "TEXT DEFAULT ''"),
                ("postmortem_path", "TEXT DEFAULT ''"),
                ("postmortem_approved_at", "DATETIME"),
                ("commander", "TEXT DEFAULT ''"),
                ("triaged_at", "DATETIME"),
                ("mitigated_at", "DATETIME"),
                ("closed_at", "DATETIME"),
            ],
            "knowledge_mesh_nodes": [
                ("file_path", "TEXT DEFAULT ''"),
                ("tags_json", "TEXT DEFAULT '[]'"),
                ("summary", "TEXT DEFAULT ''"),
                ("reviewed_by", "TEXT DEFAULT ''"),
            ],
        }
        for tbl_name, col_defs in pslc_migrations.items():
            existing_tbl_cols = {row[1] for row in cursor.execute(f"PRAGMA table_info({tbl_name});").fetchall()}
            for col_name, col_def in col_defs:
                if col_name not in existing_tbl_cols:
                    cursor.execute(f"ALTER TABLE {tbl_name} ADD COLUMN {col_name} {col_def};")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS manual_drill_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            drill_type TEXT NOT NULL,
            engineer TEXT NOT NULL,
            service_id TEXT DEFAULT '',
            scenario TEXT DEFAULT '',
            outcome TEXT DEFAULT 'passed',
            notes TEXT DEFAULT '',
            conducted_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS deployments (
            deployment_id TEXT PRIMARY KEY,
            task_id TEXT DEFAULT '',
            service_id TEXT NOT NULL,
            environment TEXT DEFAULT 'prod',
            status TEXT DEFAULT 'succeeded',
            deployed_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS competency_matrix (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            component TEXT NOT NULL,
            engineer TEXT NOT NULL,
            competency_level TEXT DEFAULT 'primary',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(component, engineer)
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS phase_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            phase INTEGER NOT NULL,
            attempt_count INTEGER DEFAULT 1,
            last_error TEXT,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(task_id, phase)
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS product_signals (
            signal_id TEXT PRIMARY KEY,
            source_type TEXT NOT NULL,
            service_id TEXT DEFAULT '',
            category TEXT NOT NULL DEFAULT 'value',
            severity TEXT DEFAULT 'medium',
            metric_name TEXT DEFAULT '',
            metric_value TEXT DEFAULT '',
            summary TEXT NOT NULL,
            evidence_ref TEXT DEFAULT '',
            raw_hash TEXT UNIQUE,
            status TEXT DEFAULT 'open',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS product_opportunities (
            opportunity_id TEXT PRIMARY KEY,
            outcome_metric TEXT NOT NULL,
            title TEXT NOT NULL,
            problem_statement TEXT DEFAULT '',
            target_segment TEXT DEFAULT '',
            service_id TEXT DEFAULT '',
            linked_signal_ids_json TEXT DEFAULT '[]',
            evidence_gap TEXT DEFAULT '',
            confidence REAL DEFAULT 0.5,
            status TEXT DEFAULT 'open',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS backlog_items (
            item_id TEXT PRIMARY KEY,
            opportunity_id TEXT DEFAULT '',
            service_id TEXT DEFAULT '',
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'value',
            hypothesis TEXT DEFAULT '',
            appetite TEXT DEFAULT 'S',
            evidence_refs_json TEXT DEFAULT '[]',
            evidence_count INTEGER DEFAULT 0,
            unvalidated_hypothesis INTEGER DEFAULT 1,
            reach REAL DEFAULT 100.0,
            impact REAL DEFAULT 1.0,
            confidence REAL DEFAULT 0.5,
            effort REAL DEFAULT 1.0,
            value_lift REAL DEFAULT 5.0,
            engagement_lift REAL DEFAULT 5.0,
            quality_lift REAL DEFAULT 5.0,
            rice_score REAL DEFAULT 0.0,
            wsjf_score REAL DEFAULT 0.0,
            composite_score REAL DEFAULT 0.0,
            quadrant TEXT DEFAULT 'fill_in',
            scoring_rationale TEXT DEFAULT '',
            target_kpi TEXT DEFAULT '',
            out_of_scope TEXT DEFAULT '',
            status TEXT DEFAULT 'proposed',
            approved_by TEXT DEFAULT '',
            promoted_task_id TEXT DEFAULT '',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS outcome_reviews (
            review_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            backlog_item_id TEXT DEFAULT '',
            service_id TEXT DEFAULT '',
            target_kpi_json TEXT DEFAULT '{}',
            observed_kpi_json TEXT DEFAULT '{}',
            verdict TEXT NOT NULL DEFAULT 'inconclusive',
            notes TEXT DEFAULT '',
            follow_up_item_id TEXT DEFAULT '',
            reviewed_by TEXT DEFAULT '',
            reviewed_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        # Idempotent deployments migrations for release/rollback provenance (ngpowers-events P3)
        dep_cols = {row[1] for row in cursor.execute("PRAGMA table_info(deployments);").fetchall()}
        for col_name, col_def in (
            ("commit_sha", "TEXT DEFAULT ''"),
            ("release_version", "TEXT DEFAULT ''"),
            ("rolled_back_at", "DATETIME"),
            ("rollback_reason", "TEXT DEFAULT ''"),
        ):
            if col_name not in dep_cols:
                cursor.execute(f"ALTER TABLE deployments ADD COLUMN {col_name} {col_def};")

        # ngpowers-events tables (zero-infra event log, dedup groups, proposals, feedback, crash recovery)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS event_watermarks (
            source_id TEXT PRIMARY KEY,
            connector_type TEXT NOT NULL DEFAULT '',
            cursor_json TEXT DEFAULT '{}',
            last_poll_at DATETIME,
            last_event_at DATETIME,
            avg_interval_sec REAL DEFAULT 0.0,
            consecutive_errors INTEGER DEFAULT 0,
            last_error TEXT DEFAULT '',
            status TEXT DEFAULT 'ok',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS domain_events (
            event_id TEXT PRIMARY KEY,
            idempotency_key TEXT UNIQUE NOT NULL,
            source_id TEXT NOT NULL DEFAULT '',
            service_id TEXT DEFAULT '',
            event_type TEXT NOT NULL DEFAULT 'ops.error',
            trust_level TEXT NOT NULL DEFAULT 'semi_trusted',
            severity TEXT DEFAULT 'error',
            release_sha TEXT DEFAULT '',
            strict_fp TEXT DEFAULT '',
            coarse_fp TEXT DEFAULT '',
            group_id TEXT DEFAULT '',
            correlation_id TEXT DEFAULT '',
            causation_id TEXT DEFAULT '',
            chain_depth INTEGER DEFAULT 0,
            actor TEXT DEFAULT 'external',
            payload_redacted_json TEXT DEFAULT '{}',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_domain_events_source_time ON domain_events(source_id, created_at);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_domain_events_group ON domain_events(group_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_domain_events_fp ON domain_events(strict_fp);")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS error_groups (
            group_id TEXT PRIMARY KEY,
            service_id TEXT DEFAULT '',
            strict_fp TEXT UNIQUE NOT NULL,
            coarse_fp TEXT DEFAULT '',
            title TEXT DEFAULT '',
            status TEXT DEFAULT 'NEW',
            severity TEXT DEFAULT 'error',
            priority_score REAL DEFAULT 0.0,
            occurrence_count INTEGER DEFAULT 1,
            suppressed_pending_deploy_count INTEGER DEFAULT 0,
            attempts_count INTEGER DEFAULT 0,
            first_seen_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_seen_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            cooldown_until DATETIME,
            linked_task_id TEXT DEFAULT '',
            parent_group_id TEXT DEFAULT '',
            fix_commit_sha TEXT DEFAULT '',
            fix_merged_at DATETIME,
            prod_deployed_at DATETIME,
            reservoir_samples_json TEXT DEFAULT '[]',
            entropy_score REAL DEFAULT 0.0,
            ema_rate_per_hour REAL DEFAULT 0.0,
            flap_count INTEGER DEFAULT 0,
            last_status_change_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_error_groups_priority ON error_groups(status, priority_score DESC);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_error_groups_service ON error_groups(service_id, status);")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS dedup_rules (
            rule_id TEXT PRIMARY KEY,
            name TEXT NOT NULL DEFAULT '',
            origin TEXT NOT NULL DEFAULT 'user',
            rule_type TEXT NOT NULL DEFAULT 'token_normalizer',
            pattern_spec_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'SHADOW',
            proposed_by_proposal_id TEXT DEFAULT '',
            collision_count INTEGER DEFAULT 0,
            shadow_hits INTEGER DEFAULT 0,
            active_hits INTEGER DEFAULT 0,
            rolled_back_reason TEXT DEFAULT '',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS agent_proposals (
            proposal_id TEXT PRIMARY KEY,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            recommended_action TEXT NOT NULL,
            recommended_value TEXT DEFAULT '',
            confidence REAL DEFAULT 0.5,
            rationale TEXT DEFAULT '',
            evidence_json TEXT DEFAULT '[]',
            blast_radius_json TEXT DEFAULT '{}',
            companion_rule_id TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'PENDING',
            decided_by TEXT DEFAULT '',
            decided_value TEXT DEFAULT '',
            decided_reason TEXT DEFAULT '',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            decided_at DATETIME
        );""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_agent_proposals_status ON agent_proposals(status, created_at DESC);")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS proposal_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proposal_id TEXT NOT NULL,
            target_type TEXT NOT NULL,
            recommended_action TEXT NOT NULL,
            decision TEXT NOT NULL,
            human_override TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            service_id TEXT DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS event_inbox (
            inbox_id TEXT PRIMARY KEY,
            group_id TEXT DEFAULT '',
            rule_id TEXT DEFAULT '',
            action_tier TEXT NOT NULL DEFAULT 'L1_register',
            executor_used TEXT DEFAULT 'deterministic',
            shadow_simulated INTEGER DEFAULT 0,
            worktree_path TEXT DEFAULT '',
            brief_path TEXT DEFAULT '',
            pr_url TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'QUEUED',
            crash_retries INTEGER DEFAULT 0,
            owner_instance_uuid TEXT DEFAULT '',
            token_input INTEGER DEFAULT 0,
            token_output INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            finished_at DATETIME,
            error_summary TEXT DEFAULT ''
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS event_budget_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bucket TEXT NOT NULL DEFAULT 'general',
            severity TEXT NOT NULL DEFAULT 'error',
            inbox_id TEXT DEFAULT '',
            rule_id TEXT DEFAULT '',
            token_input INTEGER DEFAULT 0,
            token_output INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            recorded_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_event_budget_time ON event_budget_ledger(recorded_at);")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS daemon_runtime_state (
            singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
            desired_state TEXT NOT NULL DEFAULT 'STOPPED',
            instance_uuid TEXT DEFAULT '',
            pid INTEGER DEFAULT 0,
            process_create_time REAL DEFAULT 0.0,
            os_boot_id TEXT DEFAULT '',
            heartbeat_at DATETIME,
            started_at DATETIME,
            stopped_reason TEXT DEFAULT '',
            last_backup_at DATETIME,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS outbox_intents (
            intent_id TEXT PRIMARY KEY,
            inbox_id TEXT DEFAULT '',
            group_id TEXT DEFAULT '',
            strict_fp TEXT DEFAULT '',
            intent_type TEXT NOT NULL,
            external_ref TEXT DEFAULT '',
            payload_json TEXT DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'PENDING',
            external_source TEXT DEFAULT '',
            external_synced_at DATETIME,
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_worktrees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            repo_dir TEXT NOT NULL,
            component TEXT NOT NULL DEFAULT '',
            branch_name TEXT NOT NULL,
            worktree_path TEXT NOT NULL,
            stream TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(task_id, repo_dir, branch_name)
        );""")
        existing_wt_cols = {row[1] for row in cursor.execute("PRAGMA table_info(task_worktrees);").fetchall()}
        if "stream" not in existing_wt_cols:
            cursor.execute("ALTER TABLE task_worktrees ADD COLUMN stream TEXT NOT NULL DEFAULT '';")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_task_worktrees_task ON task_worktrees(task_id, status);")

        self.conn.commit()
        self.close()

    def quick_check(self):
        """Run SQLite PRAGMA quick_check and return (is_ok, detail)."""
        self.connect()
        try:
            rows = self.conn.cursor().execute("PRAGMA quick_check;").fetchall()
            messages = [str(r[0]) for r in rows] if rows else []
            ok = len(messages) == 1 and messages[0].lower() == "ok"
            return ok, "; ".join(messages) if messages else "empty result"
        except sqlite3.Error as exc:
            return False, str(exc)
        finally:
            self.close()

    def backup_to_file(self, backup_dir=None, max_backups=3):
        """Create an atomic online SQLite backup with rotation (used for crash recovery)."""
        from datetime import datetime, timezone

        db_dir = os.path.dirname(os.path.abspath(self.db_path))
        target_dir = os.path.abspath(backup_dir or os.path.join(db_dir, "backups"))
        os.makedirs(target_dir, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest_path = os.path.join(target_dir, f"state_{ts}.db.bak")

        self.connect()
        dst_conn = None
        try:
            dst_conn = sqlite3.connect(dest_path, timeout=30.0)
            self.conn.backup(dst_conn)
        finally:
            if dst_conn is not None:
                try:
                    dst_conn.close()
                except sqlite3.Error:
                    pass
            self.close()

        # Rotate older backups beyond max_backups
        keep = max(1, int(max_backups))
        existing = sorted(
            [
                os.path.join(target_dir, name)
                for name in os.listdir(target_dir)
                if name.startswith("state_") and name.endswith(".db.bak")
            ]
        )
        removed = []
        while len(existing) > keep:
            old_path = existing.pop(0)
            try:
                os.remove(old_path)
                removed.append(old_path)
            except OSError:
                pass
        return {"backup_path": dest_path, "retained": len(existing), "removed": removed}

    def run_query(self, query, params=(), commit=False, fetch_all=True):
        self.connect()
        try:
            cursor = self.conn.cursor()
            cursor.execute(query, params)
            res = None
            if commit:
                self.conn.commit()
            else:
                res = cursor.fetchall() if fetch_all else cursor.fetchone()
            return res
        finally:
            self.close()

    def init_task(
        self,
        task_id,
        branch_name,
        track="full",
        accountable_human="",
        owner_role="",
        sdd_spec_id="",
        artifact_dir="",
        item_type="",
        parent_id="",
        title="",
        service_id="",
        external_key="",
        spec_path="",
        status="",
    ):
        task_id = validate_safe_identifier(task_id, "task_id")
        norm_type = str(item_type or "").strip().lower()
        if norm_type and norm_type not in VALID_ITEM_TYPES:
            raise ValueError(f"Invalid item_type '{item_type}'. Expected one of: {', '.join(VALID_ITEM_TYPES)}")
        norm_status = str(status or "").strip().lower()
        if norm_status and norm_status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status '{status}'. Expected one of: {', '.join(VALID_TASK_STATUSES)}")

        existing_row = self.run_query(
            "SELECT task_id, status FROM tasks WHERE task_id = ? LIMIT 1;",
            (task_id,),
            fetch_all=False,
        )
        existed = existing_row is not None
        insert_type = norm_type or "task"
        insert_status = norm_status or "active"
        planning_placeholders = ", ".join(f"'{s}'" for s in PLANNING_TASK_STATUSES)
        query = f"""
        INSERT INTO tasks (
            task_id, branch_name, status, track, accountable_human, owner_role, sdd_spec_id,
            item_type, parent_id, title, service_id, external_key, spec_path,
            created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT(task_id) DO UPDATE SET
            branch_name = CASE
                WHEN LOWER(COALESCE(tasks.branch_name, '')) IN ('', 'main', 'master', 'develop', 'dev', 'trunk', 'head')
                     AND LOWER(COALESCE(excluded.branch_name, '')) NOT IN ('', 'main', 'master', 'develop', 'dev', 'trunk', 'head')
                THEN excluded.branch_name
                ELSE tasks.branch_name
            END,
            status = CASE
                WHEN ? != '' THEN ?
                WHEN LOWER(COALESCE(tasks.status, '')) IN ({planning_placeholders}) THEN 'active'
                ELSE COALESCE(NULLIF(tasks.status, ''), 'active')
            END,
            track = CASE WHEN excluded.track != '' THEN excluded.track ELSE tasks.track END,
            accountable_human = CASE WHEN excluded.accountable_human != '' THEN excluded.accountable_human ELSE tasks.accountable_human END,
            owner_role = CASE WHEN excluded.owner_role != '' THEN excluded.owner_role ELSE tasks.owner_role END,
            sdd_spec_id = CASE WHEN excluded.sdd_spec_id != '' THEN excluded.sdd_spec_id ELSE tasks.sdd_spec_id END,
            item_type = CASE WHEN ? != '' THEN ? ELSE COALESCE(NULLIF(tasks.item_type, ''), 'task') END,
            parent_id = CASE WHEN excluded.parent_id != '' THEN excluded.parent_id ELSE tasks.parent_id END,
            title = CASE WHEN excluded.title != '' THEN excluded.title ELSE tasks.title END,
            service_id = CASE WHEN excluded.service_id != '' THEN excluded.service_id ELSE tasks.service_id END,
            external_key = CASE WHEN excluded.external_key != '' THEN excluded.external_key ELSE tasks.external_key END,
            spec_path = CASE WHEN excluded.spec_path != '' THEN excluded.spec_path ELSE tasks.spec_path END,
            updated_at = CURRENT_TIMESTAMP;
        """
        self.run_query(
            query,
            (
                task_id, branch_name, insert_status, track, accountable_human, owner_role, sdd_spec_id,
                insert_type, parent_id, title, service_id, external_key, spec_path,
                norm_status, norm_status, norm_type, norm_type,
            ),
            commit=True,
        )
        if artifact_dir:
            self.set_artifact_dir(task_id, artifact_dir, overwrite=not existed)
        if not existed:
            self._record_phase_entry(task_id, 0)
        return {"status": "success", "message": f"Task {task_id} initialized in DB: {self.db_path}", "track": track}

    @staticmethod
    def _normalize_worktree_path_field(path_value: str) -> str:
        """Normalize a repository or worktree path string for consistent storage."""
        raw = str(path_value or "").strip()
        if not raw:
            return "."
        return os.path.normpath(raw).replace("\\", "/")

    def register_task_worktree(
        self,
        task_id: str,
        repo_dir: str,
        branch_name: str,
        worktree_path: str,
        component: str = "",
        status: str = "active",
        stream: str = "",
    ) -> dict:
        """Register or update an isolated worktree entry for a task in task_worktrees."""
        task_id = validate_safe_identifier(task_id, "task_id")
        norm_repo = self._normalize_worktree_path_field(repo_dir)
        norm_wt = self._normalize_worktree_path_field(worktree_path)
        comp_val = str(component or "").strip()
        branch_val = str(branch_name or "").strip()
        status_val = str(status or "active").strip().lower() or "active"
        stream_val = str(stream or "").strip().lower()

        query = """
        INSERT INTO task_worktrees (
            task_id, repo_dir, component, branch_name, worktree_path, stream, status, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT(task_id, repo_dir, branch_name) DO UPDATE SET
            component = CASE WHEN excluded.component != '' THEN excluded.component ELSE task_worktrees.component END,
            worktree_path = excluded.worktree_path,
            stream = CASE WHEN excluded.stream != '' THEN excluded.stream ELSE task_worktrees.stream END,
            status = excluded.status,
            updated_at = CURRENT_TIMESTAMP;
        """
        self.run_query(
            query,
            (task_id, norm_repo, comp_val, branch_val, norm_wt, stream_val, status_val),
            commit=True,
        )
        return {
            "status": "success",
            "task_id": task_id,
            "repo_dir": norm_repo,
            "component": comp_val,
            "branch_name": branch_val,
            "worktree_path": norm_wt,
            "stream": stream_val,
            "worktree_status": status_val,
        }

    def get_task_worktrees(self, task_id: str, active_only: bool = False) -> list:
        """Return registered worktrees for task_id, optionally filtered to status == 'active'."""
        task_id = validate_safe_identifier(task_id, "task_id")
        if active_only:
            rows = self.run_query(
                "SELECT id, task_id, repo_dir, component, branch_name, worktree_path, stream, status, created_at, updated_at "
                "FROM task_worktrees WHERE task_id = ? AND status = 'active' ORDER BY id ASC;",
                (task_id,),
            ) or []
        else:
            rows = self.run_query(
                "SELECT id, task_id, repo_dir, component, branch_name, worktree_path, stream, status, created_at, updated_at "
                "FROM task_worktrees WHERE task_id = ? ORDER BY id ASC;",
                (task_id,),
            ) or []
        return [
            {
                "id": r[0],
                "task_id": r[1],
                "repo_dir": r[2],
                "component": r[3],
                "branch_name": r[4],
                "worktree_path": r[5],
                "stream": r[6] or "",
                "status": r[7],
                "created_at": r[8],
                "updated_at": r[9],
            }
            for r in rows
        ]

    def update_task_worktree_status(
        self,
        task_id: str,
        branch_name: str,
        status: str,
        repo_dir: str = None,
    ) -> dict:
        """Update status of registered worktree record(s) for task_id and branch_name."""
        task_id = validate_safe_identifier(task_id, "task_id")
        status_val = str(status or "").strip().lower()
        branch_val = str(branch_name or "").strip()

        self.connect()
        try:
            cur = self.conn.cursor()
            if repo_dir is not None:
                norm_repo = self._normalize_worktree_path_field(repo_dir)
                cur.execute(
                    "UPDATE task_worktrees SET status = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE task_id = ? AND branch_name = ? AND repo_dir = ?;",
                    (status_val, task_id, branch_val, norm_repo),
                )
                updated = cur.rowcount
                if updated == 0:
                    # Fallback matching relative vs absolute repo_dir paths
                    project_root = resolve_project_root_from_db(self.db_path)
                    target_abs = os.path.normcase(
                        os.path.abspath(repo_dir if os.path.isabs(repo_dir) else os.path.join(project_root, repo_dir))
                    )
                    cand_rows = cur.execute(
                        "SELECT id, repo_dir FROM task_worktrees WHERE task_id = ? AND branch_name = ?;",
                        (task_id, branch_val),
                    ).fetchall() or []
                    matched_ids = []
                    for row_id, stored_repo in cand_rows:
                        stored_abs = os.path.normcase(
                            os.path.abspath(
                                stored_repo if os.path.isabs(stored_repo) else os.path.join(project_root, stored_repo)
                            )
                        )
                        if stored_abs == target_abs:
                            matched_ids.append(row_id)
                    for row_id in matched_ids:
                        cur.execute(
                            "UPDATE task_worktrees SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                            (status_val, row_id),
                        )
                        updated += cur.rowcount
            else:
                cur.execute(
                    "UPDATE task_worktrees SET status = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE task_id = ? AND branch_name = ?;",
                    (status_val, task_id, branch_val),
                )
                updated = cur.rowcount
            self.conn.commit()
            return {"status": "success", "updated": updated}
        finally:
            self.close()

    def reconcile_task_worktrees(self, project_root: str = None, task_id: str = None) -> dict:
        """
        Reconcile active task_worktrees rows against filesystem and Git worktree state.
        Relocates rows when the same (repo_dir, branch_name) moved to another existing worktree,
        and marks missing non-existent entries as 'removed'.
        """
        resolved_root = os.path.abspath(project_root or resolve_project_root_from_db(self.db_path))
        if task_id:
            task_id = validate_safe_identifier(task_id, "task_id")

        from load_config import list_repo_worktrees

        self.connect()
        pruned = []
        relocated = []
        try:
            cur = self.conn.cursor()
            if task_id:
                rows = cur.execute(
                    "SELECT id, task_id, repo_dir, component, branch_name, worktree_path "
                    "FROM task_worktrees WHERE task_id = ? AND status = 'active' ORDER BY id ASC;",
                    (task_id,),
                ).fetchall() or []
            else:
                rows = cur.execute(
                    "SELECT id, task_id, repo_dir, component, branch_name, worktree_path "
                    "FROM task_worktrees WHERE status = 'active' ORDER BY id ASC;"
                ).fetchall() or []

            repo_wt_cache = {}
            for row_id, r_tid, r_repo, r_comp, r_branch, r_wt in rows:
                wt_raw = str(r_wt or "").strip()
                wt_abs = (
                    os.path.abspath(wt_raw if os.path.isabs(wt_raw) else os.path.join(resolved_root, wt_raw))
                    if wt_raw
                    else ""
                )
                if wt_abs and os.path.isdir(wt_abs):
                    continue

                repo_raw = str(r_repo or "").strip()
                repo_abs = (
                    os.path.abspath(repo_raw if os.path.isabs(repo_raw) else os.path.join(resolved_root, repo_raw))
                    if repo_raw
                    else ""
                )
                live_wt_path = None
                if repo_abs and os.path.exists(os.path.join(repo_abs, ".git")) and r_branch:
                    norm_repo = os.path.normcase(repo_abs)
                    if norm_repo not in repo_wt_cache:
                        repo_wt_cache[norm_repo] = list_repo_worktrees(repo_abs)
                    for wt in repo_wt_cache[norm_repo]:
                        if wt.get("is_main"):
                            continue
                        if wt.get("branch") == r_branch and os.path.isdir(wt.get("path", "")):
                            live_wt_path = os.path.abspath(wt["path"])
                            break

                if live_wt_path:
                    norm_live = self._normalize_worktree_path_field(live_wt_path)
                    cur.execute(
                        "UPDATE task_worktrees SET worktree_path = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                        (norm_live, row_id),
                    )
                    relocated.append({
                        "id": row_id,
                        "task_id": r_tid,
                        "repo_dir": r_repo,
                        "branch_name": r_branch,
                        "old_path": wt_raw,
                        "new_path": norm_live,
                    })
                else:
                    cur.execute(
                        "UPDATE task_worktrees SET status = 'removed', updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                        (row_id,),
                    )
                    pruned.append({
                        "id": row_id,
                        "task_id": r_tid,
                        "repo_dir": r_repo,
                        "branch_name": r_branch,
                        "worktree_path": wt_raw,
                    })

            if pruned or relocated:
                self.conn.commit()
            return {
                "status": "success",
                "pruned_count": len(pruned),
                "relocated_count": len(relocated),
                "pruned": pruned,
                "relocated": relocated,
            }
        finally:
            self.close()

    def _record_phase_entry(self, task_id, phase):
        """Closes any open phase history record and logs entry into the target phase."""
        self.connect()
        try:
            cur = self.conn.cursor()
            open_row = cur.execute(
                "SELECT id, phase FROM task_phase_history WHERE task_id = ? AND exited_at IS NULL ORDER BY id DESC LIMIT 1;",
                (task_id,),
            ).fetchone()
            if open_row and open_row[1] == phase:
                return
            if open_row:
                cur.execute(
                    "UPDATE task_phase_history SET exited_at = CURRENT_TIMESTAMP WHERE id = ?;",
                    (open_row[0],),
                )
            cur.execute(
                "INSERT INTO task_phase_history (task_id, phase, entered_at) VALUES (?, ?, CURRENT_TIMESTAMP);",
                (task_id, phase),
            )
            self.conn.commit()
        finally:
            self.close()

    def get_task_branch(self, task_id):
        """Returns the registered Git branch for a task, or None if not found."""
        row = self.run_query("SELECT branch_name FROM tasks WHERE task_id = ? LIMIT 1;", (task_id,), fetch_all=False)
        return row[0] if row and row[0] else None

    def get_task_track(self, task_id):
        """Returns the process track for a task ('full', 'lite', 'fast_track', 'hotfix')."""
        row = self.run_query("SELECT track FROM tasks WHERE task_id = ? LIMIT 1;", (task_id,), fetch_all=False)
        return (row[0] if row and row[0] else "full")

    def get_circuit_breaker_status(self, task_id):
        """Returns defect/vulnerability circuit breaker status with configured thresholds."""
        open_def = self.run_query("SELECT COUNT(*) FROM defects WHERE task_id = ? AND status = 'open';", (task_id,), fetch_all=False)[0]
        open_vuln = self.run_query("SELECT COUNT(*) FROM vulnerabilities WHERE task_id = ? AND status = 'open';", (task_id,), fetch_all=False)[0]
        max_edits = 5
        max_errors = 5
        try:
            from load_config import load_config
            project_root = resolve_project_root_from_db(self.db_path)
            cb_cfg = load_config(project_root).get("circuit_breaker", {}) or {}
            max_edits = int(cb_cfg.get("max_file_edits_without_check", 5))
            max_errors = int(cb_cfg.get("max_triage_errors", 5))
        except (ImportError, OSError, ValueError):
            pass
        return {
            "open_defects": open_def,
            "open_vulnerabilities": open_vuln,
            "max_file_edits_without_check": max_edits,
            "max_triage_errors": max_errors,
            "tripped": (open_def + open_vuln) >= max_errors,
        }

    def _task_exists(self, task_id):
        """Return True when task_id exists in the tasks table."""
        row = self.run_query(
            "SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;",
            (task_id,),
            fetch_all=False,
        )
        return row is not None

    def _require_initialized_task(self, task_id):
        """Validate task_id and raise an actionable error if the task is not initialized."""
        task_id = validate_safe_identifier(task_id, "task_id")
        if not self._task_exists(task_id):
            raise ValueError(
                f"Task '{task_id}' is not initialized in state.db. "
                f"Run 'ngpowers state init-task --task {task_id}' first."
            )
        return task_id

    def update_phase(self, task_id, phase, status=None):
        norm_status = None
        if status is not None:
            norm_status = str(status).strip().lower()
            if norm_status not in VALID_TASK_STATUSES:
                raise ValueError(
                    f"Invalid task status '{status}'. Expected one of: {', '.join(VALID_TASK_STATUSES)}"
                )
        task_id = self._require_initialized_task(task_id)
        if norm_status is not None:
            query = "UPDATE tasks SET current_phase = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;"
            self.run_query(query, (phase, norm_status, task_id), commit=True)
            self._record_phase_entry(task_id, phase)
            return {
                "status": "success",
                "message": f"Task {task_id} moved to phase {phase} (status={norm_status}).",
                "phase": phase,
                "task_status": norm_status,
            }
        query = "UPDATE tasks SET current_phase = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;"
        self.run_query(query, (phase, task_id), commit=True)
        self._record_phase_entry(task_id, phase)
        return {"status": "success", "message": f"Task {task_id} moved to phase {phase}."}

    def write_handoff(self, task_id, sender, recipient, action, payload_data):
        task_id = self._require_initialized_task(task_id)
        payload_str = json.dumps(payload_data)
        query = """
        INSERT INTO handoffs (task_id, sender, recipient, action, payload)
        VALUES (?, ?, ?, ?, ?);
        """
        self.run_query(query, (task_id, sender, recipient, action, payload_str), commit=True)
        return {"status": "success", "message": "Handoff transaction logged."}

    def add_defect(self, task_id, file_path, line_number, description):
        task_id = self._require_initialized_task(task_id)
        query = """
        INSERT INTO defects (task_id, file_path, line_number, description)
        VALUES (?, ?, ?, ?);
        """
        self.run_query(query, (task_id, file_path, line_number, description), commit=True)
        return {"status": "success", "message": "Defect added."}

    def resolve_defect(self, defect_id):
        query = "UPDATE defects SET status = 'resolved', resolved_at = CURRENT_TIMESTAMP WHERE id = ?;"
        self.run_query(query, (defect_id,), commit=True)
        return {"status": "success", "message": f"Defect {defect_id} resolved."}

    def add_vulnerability(self, task_id, severity, file_path, line_number, description):
        task_id = self._require_initialized_task(task_id)
        query = """
        INSERT INTO vulnerabilities (task_id, severity, file_path, line_number, description)
        VALUES (?, ?, ?, ?, ?);
        """
        self.run_query(query, (task_id, severity, file_path, line_number, description), commit=True)
        return {"status": "success", "message": "Vulnerability added."}

    def mitigate_vulnerability(self, vuln_id, status="mitigated"):
        norm_status = str(status or "mitigated").strip().lower()
        if norm_status not in ("mitigated", "false_positive"):
            raise ValueError(
                f"Invalid mitigation status '{status}'. Expected 'mitigated' or 'false_positive'."
            )
        query = "UPDATE vulnerabilities SET status = ?, mitigated_at = CURRENT_TIMESTAMP WHERE id = ?;"
        self.run_query(query, (norm_status, vuln_id), commit=True)
        return {"status": "success", "message": f"Vulnerability {vuln_id} marked as {norm_status}."}

    def mark_vulnerability_false_positive(self, vuln_id):
        return self.mitigate_vulnerability(vuln_id, status="false_positive")

    def upsert_episodic_memory(self, task_id, objective="", facts=None, hypotheses=None, next_action=""):
        """Stores or updates episodic scratchpad memory in SQLite."""
        ensure_task = """
        INSERT INTO tasks (task_id, branch_name, updated_at)
        VALUES (?, 'main', CURRENT_TIMESTAMP)
        ON CONFLICT(task_id) DO NOTHING;
        """
        self.run_query(ensure_task, (task_id,), commit=True)

        facts_json = json.dumps(facts if facts is not None else [])
        hypo_json = json.dumps(hypotheses if hypotheses is not None else [])
        query = """
        INSERT INTO episodic_memory (task_id, objective, facts, hypotheses, next_action, updated_at)
        VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(task_id) DO UPDATE SET
            objective = CASE WHEN ? != '' THEN ? ELSE episodic_memory.objective END,
            facts = CASE WHEN ? != '[]' THEN ? ELSE episodic_memory.facts END,
            hypotheses = CASE WHEN ? != '[]' THEN ? ELSE episodic_memory.hypotheses END,
            next_action = CASE WHEN ? != '' THEN ? ELSE episodic_memory.next_action END,
            updated_at = CURRENT_TIMESTAMP;
        """
        params = (
            task_id, objective, facts_json, hypo_json, next_action,
            objective, objective,
            facts_json, facts_json,
            hypo_json, hypo_json,
            next_action, next_action
        )
        self.run_query(query, params, commit=True)
        return {"status": "success", "message": f"Episodic memory updated for task {task_id}"}

    def get_episodic_memory(self, task_id):
        """Retrieves episodic scratchpad memory for a task."""
        query = "SELECT objective, facts, hypotheses, next_action, updated_at FROM episodic_memory WHERE task_id = ?;"
        row = self.run_query(query, (task_id,), commit=False, fetch_all=False)
        if not row:
            return {
                "status": "not_found",
                "task_id": task_id,
                "objective": "",
                "facts": [],
                "hypotheses": [],
                "next_action": ""
            }
        try:
            facts = json.loads(row[1]) if row[1] else []
        except (TypeError, json.JSONDecodeError):
            facts = []
        try:
            hypo = json.loads(row[2]) if row[2] else []
        except (TypeError, json.JSONDecodeError):
            hypo = []

        return {
            "status": "success",
            "task_id": task_id,
            "objective": row[0] or "",
            "facts": facts,
            "hypotheses": hypo,
            "next_action": row[3] or "",
            "updated_at": row[4]
        }

    def get_unified_context_summary(self, task_id):
        """Builds a compressed, single-shot context snapshot (<250 tokens) combining task state and memory."""
        task_info = self.get_task_status(task_id)
        mem = self.get_episodic_memory(task_id)
        circuit = self.get_circuit_breaker_status(task_id) if hasattr(self, 'get_circuit_breaker_status') else {}

        summary_lines = [
            f"# Unified Context: {task_id}",
            f"* **Branch:** {task_info.get('branch_name', 'N/A')}",
            f"* **SDLC Phase:** Phase {task_info.get('current_phase', 0)} ({task_info.get('status', 'active')})",
            f"* **Current Objective:** {mem.get('objective') or 'Execute current SDLC phase requirements.'}",
            f"* **Next Action:** {mem.get('next_action') or 'Proceed to next phase checkpoint.'}",
        ]
        if mem.get("facts"):
            summary_lines.append("\n### Verified Facts (Green):")
            for f in mem["facts"][-3:]:
                summary_lines.append(f"- {f}")
        if mem.get("hypotheses"):
            summary_lines.append("\n### Active Hypotheses:")
            for h in mem["hypotheses"][-2:]:
                summary_lines.append(f"- {h}")

        summary_text = "\n".join(summary_lines)
        return {
            "status": "success",
            "task_id": task_id,
            "phase": task_info.get("current_phase", 0),
            "summary": summary_text,
            "estimated_tokens": len(summary_text) // 4
        }

    def get_feature_report(self, task_id):
        """Generate focused Single-Feature Report for CI/CD and PR gating."""
        task_info = self.get_task_status(task_id)
        if task_info.get("status") == "error":
            return task_info

        defects = self.get_defects(task_id)
        vulnerabilities = self.get_vulnerabilities(task_id)
        handoffs = self.get_handoffs(task_id)
        art_dir = self.get_artifact_dir(task_id).get("artifact_dir", "N/A")

        open_vulns = [v for v in vulnerabilities if v["status"] == "open"]
        mitigated_vulns = [v for v in vulnerabilities if v["status"] == "mitigated"]
        fp_vulns = [v for v in vulnerabilities if v["status"] == "false_positive"]
        open_defects = [d for d in defects if d["status"] == "open"]
        resolved_defects = [d for d in defects if d["status"] == "resolved"]

        is_passed = (len(open_vulns) == 0) and (len(open_defects) == 0)

        return {
            "status": "success",
            "feature_report": {
                "task_id": task_id,
                "branch_name": task_info.get("branch_name"),
                "current_phase": task_info.get("current_phase"),
                "artifact_dir": art_dir,
                "gate_verdict": "PASSED" if is_passed else "BLOCKED",
                "ciso_vulnerabilities": {
                    "open_count": len(open_vulns),
                    "mitigated_count": len(mitigated_vulns),
                    "false_positive_count": len(fp_vulns),
                    "details": vulnerabilities
                },
                "qa_defects": {
                    "open_count": len(open_defects),
                    "resolved_count": len(resolved_defects),
                    "details": defects
                },
                "handoff_timeline": handoffs
            }
        }

    def export_feature_html_report(self, task_id, output_path=None):
        """Generate focused Single-Feature HTML Report for a specific task_id (sdlc_report_<task_id>.html)."""
        rep = self.get_feature_report(task_id)
        if rep.get("status") == "error":
            return rep

        f = rep["feature_report"]

        if not output_path:
            db_dir = os.path.dirname(self.db_path)
            output_path = os.path.join(db_dir, "reports", f"sdlc_report_{task_id}.html")

        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        verdict_color = "#4ade80" if f["gate_verdict"] == "PASSED" else "#f87171"

        html_content = f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>NGPowers Single Feature Report: {task_id}</title>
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
    <h1>🚀 NGPowers Feature Pipeline Report: {task_id}</h1>
    
    <div class="verdict-banner">
        GATE VERDICT: {f['gate_verdict']}
    </div>

    <div class="card">
        <h3>📋 Сведения о задаче</h3>
        <p><strong>Feature ID:</strong> {f['task_id']}</p>
        <p><strong>Git Branch:</strong> <code>{f['branch_name']}</code></p>
        <p><strong>Текущая Фаза SDLC:</strong> Phase {f['current_phase']}</p>
        <p><strong>Артефакты:</strong> <code>{f['artifact_dir']}</code></p>
    </div>

    <div class="card">
        <h3>🛡️ CISO Security Gate ({f['ciso_vulnerabilities']['open_count']} Open / {f['ciso_vulnerabilities']['mitigated_count']} Mitigated)</h3>
        <table>
            <thead><tr><th>Severity</th><th>File</th><th>Description</th><th>Status</th></tr></thead>
            <tbody>
"""
        for v in f["ciso_vulnerabilities"]["details"]:
            sev_color = "#f87171" if v["severity"] in ("high", "critical") else "#fbbf24"
            html_content += f"""<tr>
                <td><span style="color:{sev_color}; font-weight:bold;">{v['severity'].upper()}</span></td>
                <td><code>{v['file_path']}:{v['line_number']}</code></td>
                <td>{v['description']}</td>
                <td><b>{v['status']}</b></td>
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
                <td><code>{d['file_path']}:{d['line_number']}</code></td>
                <td>{d['description']}</td>
                <td><b>{d['status']}</b></td>
            </tr>"""

        html_content += """
            </tbody>
        </table>
    </div>

    <div class="card">
        <h3>⏳ Handoff Timeline (Передача ответственности)</h3>
        <ul>
"""
        for h in f["handoff_timeline"]:
            html_content += f"<li><b>{h['timestamp']}</b>: <code>{h['sender']}</code> ➔ <code>{h['recipient']}</code> (Action: <i>{h['action']}</i>)</li>"

        html_content += """
        </ul>
    </div>
</body>
</html>
"""
        with open(output_path, "w", encoding="utf-8") as file:
            file.write(html_content)

        return {"status": "success", "message": f"Single Feature HTML report exported to: {output_path}", "output_path": output_path}

    def get_task_status(self, task_id):
        task_data = self.run_query(
            "SELECT task_id, branch_name, current_phase, status, "
            "COALESCE(NULLIF(item_type, ''), 'task'), COALESCE(parent_id, ''), "
            "COALESCE(title, ''), COALESCE(service_id, ''), COALESCE(external_key, ''), "
            "wave, COALESCE(spec_path, ''), COALESCE(backlog_item_id, '') "
            "FROM tasks WHERE task_id = ?;",
            (task_id,),
            fetch_all=False,
        )
        if not task_data:
            return {"status": "error", "message": f"Task {task_id} not found."}

        defects_count = self.run_query("SELECT COUNT(*) FROM defects WHERE task_id = ? AND status = 'open';", (task_id,), fetch_all=False)[0]
        vulns_count = self.run_query("SELECT COUNT(*) FROM vulnerabilities WHERE task_id = ? AND status = 'open';", (task_id,), fetch_all=False)[0]

        return {
            "task_id": task_data[0],
            "branch_name": task_data[1],
            "current_phase": task_data[2],
            "status": task_data[3],
            "item_type": task_data[4],
            "parent_id": task_data[5],
            "title": task_data[6],
            "service_id": task_data[7],
            "external_key": task_data[8],
            "wave": task_data[9],
            "spec_path": task_data[10],
            "backlog_item_id": task_data[11],
            "open_defects": defects_count,
            "open_vulnerabilities": vulns_count,
        }

    def get_defects(self, task_id, status=None):
        if status:
            rows = self.run_query("SELECT id, file_path, line_number, description, status FROM defects WHERE task_id = ? AND status = ?;", (task_id, status))
        else:
            rows = self.run_query("SELECT id, file_path, line_number, description, status FROM defects WHERE task_id = ?;", (task_id,))
        return [{
            "id": r[0],
            "file_path": r[1],
            "line_number": r[2],
            "description": r[3],
            "status": r[4]
        } for r in rows]

    def get_vulnerabilities(self, task_id, status=None):
        if status:
            rows = self.run_query("SELECT id, severity, file_path, line_number, description, status FROM vulnerabilities WHERE task_id = ? AND status = ?;", (task_id, status))
        else:
            rows = self.run_query("SELECT id, severity, file_path, line_number, description, status FROM vulnerabilities WHERE task_id = ?;", (task_id,))
        return [{
            "id": r[0],
            "severity": r[1],
            "file_path": r[2],
            "line_number": r[3],
            "description": r[4],
            "status": r[5]
        } for r in rows]

    def get_handoffs(self, task_id):
        rows = self.run_query("SELECT id, sender, recipient, action, payload, timestamp FROM handoffs WHERE task_id = ? ORDER BY timestamp ASC;", (task_id,))
        return [{
            "id": r[0],
            "sender": r[1],
            "recipient": r[2],
            "action": r[3],
            "payload": json.loads(r[4]) if r[4] else {},
            "timestamp": r[5]
        } for r in rows]

    def create_dispatch_handoff(
        self,
        task_id: str,
        role: str,
        stream: str = "",
        run_id: str = "",
        node_id: str = "",
        model_tier: str = "inherit",
        worktree_path: str = "",
        payload_data: Optional[dict] = None,
        handoff_id: Optional[str] = None,
        initial_status: str = "dispatched",
    ) -> dict:
        """Create a typed dispatch handoff record in state.db for a subagent assignment."""
        import re
        import uuid

        task_id = self._require_initialized_task(task_id)
        role_val = str(role or "").strip()
        if not role_val:
            raise ValueError("role must be non-empty.")
        stream_val = str(stream or "").strip().lower()
        status_val = str(initial_status or "dispatched").strip().lower()
        if status_val not in VALID_DISPATCH_HANDOFF_STATUSES:
            raise ValueError(f"Invalid handoff status '{initial_status}'.")

        tag_raw = (stream_val or role_val).upper()
        tag_clean = re.sub(r"[^A-Z0-9]+", "", tag_raw)[:10] or "WORKER"
        hid = str(handoff_id or "").strip() or f"HND-{task_id}-{tag_clean}-{uuid.uuid4().hex[:6].upper()}"
        payload_str = json.dumps(payload_data or {}, ensure_ascii=False)
        norm_wt = self._normalize_worktree_path_field(worktree_path) if worktree_path else ""

        self.run_query(
            """
            INSERT INTO handoffs (
                task_id, sender, recipient, action, payload,
                handoff_id, run_id, node_id, stream, role, model_tier,
                status, worktree_path
            )
            VALUES (?, 'orchestrator', ?, 'dispatch', ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                task_id,
                role_val,
                payload_str,
                hid,
                str(run_id or "").strip(),
                str(node_id or "").strip(),
                stream_val,
                role_val,
                str(model_tier or "inherit").strip(),
                status_val,
                norm_wt,
            ),
            commit=True,
        )
        return {
            "status": status_val,
            "handoff_id": hid,
            "task_id": task_id,
            "role": role_val,
            "stream": stream_val,
            "run_id": str(run_id or "").strip(),
            "node_id": str(node_id or "").strip(),
            "model_tier": str(model_tier or "inherit").strip(),
            "worktree_path": norm_wt,
        }

    def complete_dispatch_handoff(
        self,
        handoff_id: str,
        status: str,
        summary: str = "",
        commit_sha: str = "",
        payload_data: Optional[dict] = None,
    ) -> dict:
        """Complete an existing typed dispatch handoff with return envelope metadata."""
        hid = str(handoff_id or "").strip()
        if not hid:
            raise ValueError("handoff_id is required.")
        norm_status = str(status or "").strip().lower()
        allowed_complete = (
            "done",
            "pass",
            "fail",
            "blocked",
            "needs_contract_change",
            "inline_override",
        )
        if norm_status not in allowed_complete:
            raise ValueError(
                f"Invalid completion status '{status}'. Expected one of: {', '.join(allowed_complete)}"
            )

        row = self.run_query(
            "SELECT task_id, role, stream, run_id, node_id, model_tier, worktree_path, payload "
            "FROM handoffs WHERE handoff_id = ? LIMIT 1;",
            (hid,),
            fetch_all=False,
        )
        if not row:
            raise FileNotFoundError(f"Dispatch handoff not found: {hid}")

        existing_payload = {}
        if row[7]:
            try:
                loaded = json.loads(row[7])
                if isinstance(loaded, dict):
                    existing_payload = loaded
            except json.JSONDecodeError:
                pass
        if isinstance(payload_data, dict):
            existing_payload.update(payload_data)

        self.run_query(
            """
            UPDATE handoffs
            SET status = ?,
                summary = ?,
                commit_sha = ?,
                payload = ?,
                completed_at = CURRENT_TIMESTAMP
            WHERE handoff_id = ?;
            """,
            (
                norm_status,
                str(summary or "").strip(),
                str(commit_sha or "").strip(),
                json.dumps(existing_payload, ensure_ascii=False),
                hid,
            ),
            commit=True,
        )
        return {
            "handoff_id": hid,
            "task_id": row[0],
            "role": row[1] or "",
            "stream": row[2] or "",
            "run_id": row[3] or "",
            "node_id": row[4] or "",
            "model_tier": row[5] or "",
            "worktree_path": row[6] or "",
            "status": norm_status,
            "commit_sha": str(commit_sha or "").strip(),
            "summary": str(summary or "").strip(),
            "payload": existing_payload,
        }

    def get_dispatch_handoffs(
        self,
        task_id: str,
        run_id: Optional[str] = None,
        node_id: Optional[str] = None,
        status: Optional[str] = None,
        role: Optional[str] = None,
        stream: Optional[str] = None,
    ) -> list:
        """Query typed dispatch handoff records for a task ordered by id ASC."""
        task_id = validate_safe_identifier(task_id, "task_id")
        clauses = ["task_id = ?", "COALESCE(handoff_id, '') != ''"]
        params = [task_id]
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(str(run_id).strip())
        if node_id is not None:
            clauses.append("node_id = ?")
            params.append(str(node_id).strip())
        if status is not None:
            clauses.append("LOWER(status) = ?")
            params.append(str(status).strip().lower())
        if role is not None:
            clauses.append("LOWER(role) = ?")
            params.append(str(role).strip().lower())
        if stream is not None:
            clauses.append("LOWER(stream) = ?")
            params.append(str(stream).strip().lower())

        where_sql = " AND ".join(clauses)
        rows = self.run_query(
            f"SELECT id, handoff_id, task_id, run_id, node_id, stream, role, model_tier, status, "
            f"worktree_path, commit_sha, summary, payload, timestamp, completed_at "
            f"FROM handoffs WHERE {where_sql} ORDER BY id ASC;",
            tuple(params),
        ) or []
        out = []
        for r in rows:
            parsed_payload = {}
            if r[12]:
                try:
                    parsed_payload = json.loads(r[12])
                except json.JSONDecodeError:
                    parsed_payload = {}
            out.append({
                "id": r[0],
                "handoff_id": r[1],
                "task_id": r[2],
                "run_id": r[3] or "",
                "node_id": r[4] or "",
                "stream": r[5] or "",
                "role": r[6] or "",
                "model_tier": r[7] or "",
                "status": (r[8] or "logged").lower(),
                "worktree_path": r[9] or "",
                "commit_sha": r[10] or "",
                "summary": r[11] or "",
                "payload": parsed_payload,
                "timestamp": r[13],
                "completed_at": r[14],
            })
        return out

    def record_task_event(
        self,
        task_id: str,
        actor_source: str,
        to_status: str,
        from_status: Optional[str] = None,
        payload: Optional[dict] = None,
    ) -> int:
        """Append a task status transition event to the task_events outbox table."""
        norm_source = str(actor_source or "cli").strip().lower()
        if norm_source not in VALID_EVENT_SOURCES:
            raise ValueError(f"Invalid actor_source '{actor_source}'. Expected one of: {', '.join(VALID_EVENT_SOURCES)}")
        norm_to = str(to_status or "").strip().lower()
        if norm_to not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status '{to_status}'.")
        if self.conn is None:
            self.connect()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = self.conn.cursor()
        try:
            cur.execute(
                """
                INSERT INTO task_events (task_id, actor_source, from_status, to_status, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    str(task_id).strip().upper(),
                    norm_source,
                    str(from_status).strip().lower() if from_status is not None else None,
                    norm_to,
                    json.dumps(payload or {}, ensure_ascii=False),
                    now_iso,
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid or 0)
        finally:
            cur.close()

    def get_event_cursor(self, consumer_id: str) -> int:
        """Return the last processed task_events ID for a consumer addon (0 if unseen)."""
        cid = validate_safe_identifier(str(consumer_id or "").strip(), "consumer_id")
        row = self.run_query(
            "SELECT last_event_id FROM event_cursors WHERE consumer_id = ? LIMIT 1;",
            (cid,),
            fetch_all=False,
        )
        return int(row[0]) if row and row[0] is not None else 0

    def advance_event_cursor(self, consumer_id: str, last_event_id: int) -> dict:
        """Persist monotonic consumer cursor checkpoint for at-least-once task_events processing."""
        cid = validate_safe_identifier(str(consumer_id or "").strip(), "consumer_id")
        ev_id = max(0, int(last_event_id))
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.run_query(
            """
            INSERT INTO event_cursors (consumer_id, last_event_id, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(consumer_id) DO UPDATE SET
                last_event_id = CASE
                    WHEN excluded.last_event_id > event_cursors.last_event_id THEN excluded.last_event_id
                    ELSE event_cursors.last_event_id
                END,
                updated_at = excluded.updated_at;
            """,
            (cid, ev_id, now_iso),
            commit=True,
        )
        return {
            "status": "success",
            "consumer_id": cid,
            "last_event_id": self.get_event_cursor(cid),
            "updated_at": now_iso,
        }

    def consume_task_events(
        self,
        consumer_id: str,
        limit: int = 100,
        actor_source: Optional[str] = None,
    ) -> dict:
        """Fetch unread task_events after consumer's persisted cursor without advancing yet."""
        cursor_id = self.get_event_cursor(consumer_id)
        events = self.get_task_events(
            after_id=cursor_id,
            actor_source=actor_source,
            limit=limit,
        )
        next_cursor = events[-1]["id"] if events else cursor_id
        return {
            "consumer_id": str(consumer_id).strip(),
            "cursor": cursor_id,
            "next_cursor": next_cursor,
            "count": len(events),
            "events": events,
        }

    def get_task_events(
        self,
        task_id: Optional[str] = None,
        after_id: int = 0,
        actor_source: Optional[str] = None,
        limit: int = 100,
    ) -> list:
        """Read ordered task_events outbox records optionally filtered by task_id, after_id, or actor_source."""
        clauses = ["id > ?"]
        params: list = [int(after_id or 0)]
        if task_id:
            clauses.append("task_id = ?")
            params.append(validate_safe_identifier(str(task_id).strip().upper(), "task_id"))
        if actor_source:
            clauses.append("LOWER(actor_source) = ?")
            params.append(str(actor_source).strip().lower())
        params.append(max(1, int(limit or 100)))
        rows = self.run_query(
            f"SELECT id, task_id, actor_source, from_status, to_status, payload_json, created_at "
            f"FROM task_events WHERE {' AND '.join(clauses)} ORDER BY id ASC LIMIT ?;",
            tuple(params),
            fetch_all=True,
        ) or []
        out = []
        for r in rows:
            parsed_p = {}
            if r[5]:
                try:
                    parsed_p = json.loads(r[5])
                except Exception:
                    parsed_p = {}
            out.append({
                "id": r[0],
                "task_id": r[1],
                "actor_source": r[2],
                "from_status": r[3],
                "to_status": r[4],
                "payload": parsed_p,
                "created_at": r[6],
            })
        return out

    def transition_task_board_status(
        self,
        task_id: str,
        to_status: str,
        actor_source: str = "cli",
        expected_version: Optional[int] = None,
        payload: Optional[dict] = None,
    ) -> dict:
        """Atomically transition task status with optimistic locking and task_events outbox emission."""
        clean_tid = validate_safe_identifier(str(task_id or "").strip().upper(), "task_id")
        norm_to = str(to_status or "").strip().lower()
        if norm_to not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status '{to_status}'. Expected one of: {', '.join(VALID_TASK_STATUSES)}")
        norm_source = str(actor_source or "cli").strip().lower()
        if norm_source not in VALID_EVENT_SOURCES:
            raise ValueError(f"Invalid actor_source '{actor_source}'. Expected one of: {', '.join(VALID_EVENT_SOURCES)}")

        if self.conn is None:
            self.connect()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = self.conn.cursor()
        try:
            row = cur.execute(
                "SELECT status, COALESCE(version, 1) FROM tasks WHERE task_id = ? LIMIT 1;",
                (clean_tid,),
            ).fetchone()
            if not row:
                raise KeyError(f"Task '{clean_tid}' not found")
            cur_status = str(row[0] or "active").strip().lower()
            cur_ver = int(row[1] or 1)
            if expected_version is not None and cur_ver != int(expected_version):
                raise ValueError(
                    f"OPTIMISTIC_LOCK_CONFLICT: task {clean_tid} expected version {expected_version}, current version {cur_ver}"
                )
            cur.execute(
                """
                UPDATE tasks
                SET status = ?,
                    version = COALESCE(version, 1) + 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE task_id = ? AND COALESCE(version, 1) = ?;
                """,
                (norm_to, clean_tid, cur_ver),
            )
            if cur.rowcount == 0:
                self.conn.rollback()
                raise ValueError(f"OPTIMISTIC_LOCK_CONFLICT: concurrent update on task {clean_tid}")
            cur.execute(
                """
                INSERT INTO task_events (task_id, actor_source, from_status, to_status, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    clean_tid,
                    norm_source,
                    cur_status,
                    norm_to,
                    json.dumps(payload or {}, ensure_ascii=False),
                    now_iso,
                ),
            )
            event_id = int(cur.lastrowid or 0)
            self.conn.commit()
            return {
                "status": "success",
                "task_id": clean_tid,
                "from_status": cur_status,
                "to_status": norm_to,
                "version": cur_ver + 1,
                "event_id": event_id,
                "actor_source": norm_source,
            }
        finally:
            cur.close()

    def get_event_cursor(self, consumer_id: str) -> int:
        """Return the last processed task_events ID for a consumer addon (0 if unseen)."""
        cid = validate_safe_identifier(str(consumer_id or "").strip(), "consumer_id")
        row = self.run_query(
            "SELECT last_event_id FROM event_cursors WHERE consumer_id = ? LIMIT 1;",
            (cid,),
            fetch_all=False,
        )
        return int(row[0]) if row and row[0] is not None else 0

    def advance_event_cursor(self, consumer_id: str, last_event_id: int) -> dict:
        """Persist monotonic consumer cursor checkpoint for at-least-once task_events processing."""
        cid = validate_safe_identifier(str(consumer_id or "").strip(), "consumer_id")
        ev_id = max(0, int(last_event_id))
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.run_query(
            """
            INSERT INTO event_cursors (consumer_id, last_event_id, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(consumer_id) DO UPDATE SET
                last_event_id = CASE
                    WHEN excluded.last_event_id > event_cursors.last_event_id THEN excluded.last_event_id
                    ELSE event_cursors.last_event_id
                END,
                updated_at = excluded.updated_at;
            """,
            (cid, ev_id, now_iso),
            commit=True,
        )
        return {
            "status": "success",
            "consumer_id": cid,
            "last_event_id": self.get_event_cursor(cid),
            "updated_at": now_iso,
        }

    def consume_task_events(
        self,
        consumer_id: str,
        limit: int = 100,
        actor_source: Optional[str] = None,
    ) -> dict:
        """Fetch unread task_events after consumer's persisted cursor without advancing yet."""
        cursor_id = self.get_event_cursor(consumer_id)
        events = self.get_task_events(
            after_id=cursor_id,
            actor_source=actor_source,
            limit=limit,
        )
        next_cursor = events[-1]["id"] if events else cursor_id
        return {
            "consumer_id": str(consumer_id).strip(),
            "cursor": cursor_id,
            "next_cursor": next_cursor,
            "count": len(events),
            "events": events,
        }

    def record_test_run(
        self,
        task_id,
        test_id,
        status,
        tier="unit",
        duration_ms=0,
        commit_sha="",
    ):
        norm_status = str(status or "").strip().lower()
        if norm_status not in ("passed", "failed", "skipped"):
            raise ValueError(f"Invalid test run status '{status}'. Expected passed|failed|skipped.")
        clean_test_id = str(test_id or "").strip()
        if not clean_test_id:
            raise ValueError("test_id must be non-empty.")
        query = """
        INSERT INTO test_runs (task_id, test_id, tier, status, duration_ms, commit_sha)
        VALUES (?, ?, ?, ?, ?, ?);
        """
        self.run_query(
            query,
            (
                str(task_id or "").strip(),
                clean_test_id,
                str(tier or "unit").strip(),
                norm_status,
                int(duration_ms or 0),
                str(commit_sha or "").strip(),
            ),
            commit=True,
        )
        return {
            "status": "recorded",
            "test_id": clean_test_id,
            "run_status": norm_status,
            "tier": str(tier or "unit").strip(),
            "commit_sha": str(commit_sha or "").strip(),
        }

    def get_flaky_candidates(self, task_id=None, commit_sha=None):
        where_clauses = []
        params = []
        if task_id:
            where_clauses.append("task_id = ?")
            params.append(str(task_id).strip())
        if commit_sha is not None and str(commit_sha).strip() != "":
            where_clauses.append("commit_sha = ?")
            params.append(str(commit_sha).strip())
        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        query = f"""
        SELECT
            test_id,
            tier,
            commit_sha,
            SUM(CASE WHEN status = 'passed' THEN 1 ELSE 0 END) AS passed_count,
            SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count
        FROM test_runs
        {where_sql}
        GROUP BY test_id, tier, commit_sha, CASE WHEN COALESCE(commit_sha, '') = '' THEN COALESCE(task_id, '') ELSE '' END
        HAVING passed_count > 0 AND failed_count > 0
        ORDER BY failed_count DESC, test_id ASC;
        """
        rows = self.run_query(query, tuple(params), fetch_all=True) or []
        return [
            {
                "test_id": r[0],
                "tier": r[1],
                "commit_sha": r[2],
                "passed_count": int(r[3] or 0),
                "failed_count": int(r[4] or 0),
                "classification": "FLAKY_CANDIDATE",
            }
            for r in rows
        ]

    @staticmethod
    def _find_existing_task_dir(project_root, active_base, task_id):
        """Find existing active task directory by exact task_id or '<task_id>_*' prefix."""
        if not project_root or not task_id:
            return None
        base_abs = active_base if os.path.isabs(active_base) else os.path.join(project_root, active_base)
        if not os.path.isdir(base_abs):
            return None
        exact = os.path.join(base_abs, task_id)
        if os.path.isdir(exact):
            return f"{active_base}/{task_id}"
        prefix = f"{task_id}_"
        for entry in sorted(os.listdir(base_abs)):
            if entry.startswith(prefix) and os.path.isdir(os.path.join(base_abs, entry)):
                return f"{active_base}/{entry}"
        return None

    def set_artifact_dir(self, task_id, artifact_dir, overwrite=True):
        """Save artifact directory for a task. When overwrite=False, keep existing non-empty entry."""
        task_id = validate_safe_identifier(task_id, "task_id")
        project_root = resolve_project_root_from_db(self.db_path)
        if project_root:
            cand = artifact_dir if os.path.isabs(artifact_dir) else os.path.join(project_root, artifact_dir)
            ensure_within_root(project_root, cand, "artifact_dir")
        task_initialized = self._task_exists(task_id)
        if not overwrite:
            existing = self.run_query(
                "SELECT artifact_dir FROM task_artifacts WHERE task_id = ?;",
                (task_id,),
                fetch_all=False
            )
            if existing and existing[0]:
                return {
                    "status": "preserved",
                    "message": f"Preserved artifact dir for {task_id}: {existing[0]}",
                    "artifact_dir": existing[0],
                    "task_initialized": task_initialized,
                }
        self.run_query(
            "INSERT INTO task_artifacts (task_id, artifact_dir) VALUES (?, ?) "
            "ON CONFLICT(task_id) DO UPDATE SET artifact_dir = excluded.artifact_dir;",
            (task_id, artifact_dir),
            commit=True
        )
        res = {
            "status": "success",
            "message": f"Artifact dir for {task_id}: {artifact_dir}",
            "task_initialized": task_initialized,
        }
        if not task_initialized:
            res["hint"] = (
                f"Task '{task_id}' is not yet initialized in tasks table; "
                f"run 'ngpowers state init-task --task {task_id}' before 'update-phase'."
            )
        return res

    def get_artifact_dir(self, task_id):
        """Get artifact directory for a task, checking existing '<task_id>_*' folders before fallback."""
        task_id = validate_safe_identifier(task_id, "task_id")
        project_root = None
        active_base = "docs/active"
        try:
            from load_config import get_docs_config
            project_root = resolve_project_root_from_db(self.db_path)
            active_base = get_docs_config(project_root).get("active_dir", "docs/active").replace("\\", "/").rstrip("/")
        except (ImportError, OSError):
            try:
                project_root = resolve_project_root_from_db(self.db_path)
            except (ImportError, OSError):
                project_root = None

        row = self.run_query(
            "SELECT artifact_dir FROM task_artifacts WHERE task_id = ?;",
            (task_id,),
            fetch_all=False
        )
        if row and row[0]:
            if project_root:
                cand = row[0] if os.path.isabs(row[0]) else os.path.join(project_root, row[0])
                ensure_within_root(project_root, cand, "artifact_dir")
                if not os.path.isdir(cand):
                    discovered = self._find_existing_task_dir(project_root, active_base, task_id)
                    if discovered:
                        ensure_within_root(project_root, os.path.join(project_root, discovered), "artifact_dir")
                        try:
                            self.set_artifact_dir(task_id, discovered, overwrite=True)
                        except sqlite3.Error:
                            pass
                        return {"status": "success", "artifact_dir": discovered}
            return {"status": "success", "artifact_dir": row[0]}

        fallback_dir = self._find_existing_task_dir(project_root, active_base, task_id) or f"{active_base}/{task_id}"
        if project_root:
            ensure_within_root(project_root, os.path.join(project_root, fallback_dir), "artifact_dir")
        # Auto-heal database record
        try:
            self.set_artifact_dir(task_id, fallback_dir, overwrite=False)
        except sqlite3.Error as exc:
            print(f"Warning: Could not auto-heal artifact_dir for {task_id}: {exc}", file=sys.stderr)
        return {"status": "success", "artifact_dir": fallback_dir}

    def update_task_state(self, task_id, phase=None, status=None):
        """Update phase and/or status for a task."""
        updates = []
        params = []
        if phase is not None:
            updates.append("current_phase = ?")
            params.append(phase)
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if not updates:
            return {"status": "success", "message": "No changes requested"}
        task_id = self._require_initialized_task(task_id)
        updates.append("updated_at = CURRENT_TIMESTAMP")
        params.append(task_id)
        query = f"UPDATE tasks SET {', '.join(updates)} WHERE task_id = ?;"
        self.run_query(query, tuple(params), commit=True)
        return {"status": "success", "message": f"Updated task {task_id} state"}

    @staticmethod
    def _normalize_prefix_token(prefix_val):
        clean = str(prefix_val or "").strip().upper()
        if not clean:
            return ""
        if not _PREFIX_TOKEN_RE.match(clean):
            raise ValueError(
                f"Invalid tracker prefix '{prefix_val}'. Must match ^[A-Z][A-Z0-9]{{1,9}}$ (e.g. NGP, CMP, PROJ)."
            )
        return clean

    @staticmethod
    def _extract_prefix_from_id(item_id):
        m = _ITEM_ID_PREFIX_RE.match(str(item_id or "").strip().upper())
        return (m.group(1), int(m.group(2))) if m else (None, None)

    def _collect_scan_roots(self, project_root):
        """Return deduplicated lists (active_dirs, epics_dirs, archive_dirs) across root and polyrepo components."""
        active_dirs = []
        epics_dirs = []
        archive_dirs = []
        seen_active = set()
        seen_epics = set()
        seen_archive = set()

        def _append_unique(target_list, seen_set, path_val):
            if not path_val:
                return
            abs_p = os.path.abspath(path_val)
            norm_p = os.path.normcase(abs_p)
            if norm_p not in seen_set:
                seen_set.add(norm_p)
                target_list.append(abs_p)

        try:
            from load_config import get_docs_path, resolve_component_paths
            _append_unique(active_dirs, seen_active, get_docs_path("active", project_root))
            _append_unique(epics_dirs, seen_epics, get_docs_path("epics", project_root))
            _append_unique(archive_dirs, seen_archive, get_docs_path("archive", project_root))
            for comp in resolve_component_paths(project_root):
                c_abs = comp.get("abs_path")
                if not c_abs or not os.path.isdir(c_abs):
                    continue
                _append_unique(active_dirs, seen_active, os.path.join(c_abs, "docs", "active"))
                _append_unique(epics_dirs, seen_epics, os.path.join(c_abs, "docs", "epics"))
                _append_unique(archive_dirs, seen_archive, os.path.join(c_abs, "docs", "archive"))
        except (ImportError, OSError, ValueError):
            _append_unique(active_dirs, seen_active, os.path.join(project_root, "docs", "active"))
            _append_unique(epics_dirs, seen_epics, os.path.join(project_root, "docs", "epics"))
            _append_unique(archive_dirs, seen_archive, os.path.join(project_root, "docs", "archive"))

        return active_dirs, epics_dirs, archive_dirs

    def _resolve_prefix(self, project_root, prefix=None, service_id=None, parent_id=None, cursor=None):
        """Resolve tracker prefix by explicit arg -> component config -> parent -> project default ('NGP')."""
        if prefix and str(prefix).strip():
            return self._normalize_prefix_token(prefix)

        if service_id and str(service_id).strip():
            try:
                from load_config import resolve_tracker_prefix
                return self._normalize_prefix_token(resolve_tracker_prefix(project_root, service_id=service_id))
            except (ImportError, OSError, ValueError):
                pass

        if parent_id and str(parent_id).strip():
            sql_parent = "SELECT service_id FROM tasks WHERE task_id = ? LIMIT 1;"
            row = (
                cursor.execute(sql_parent, (parent_id,)).fetchone()
                if cursor is not None
                else self.run_query(sql_parent, (parent_id,), fetch_all=False)
            )
            if row and row[0]:
                try:
                    from load_config import resolve_tracker_prefix
                    return self._normalize_prefix_token(resolve_tracker_prefix(project_root, service_id=row[0]))
                except (ImportError, OSError, ValueError):
                    pass
            p_pref, _ = self._extract_prefix_from_id(parent_id)
            if p_pref:
                return p_pref

        try:
            from load_config import resolve_tracker_prefix
            return self._normalize_prefix_token(resolve_tracker_prefix(project_root))
        except (ImportError, OSError, ValueError):
            return "NGP"

    def _resolve_tracker_and_docs_dirs(self, prefix=None, service_id=None):
        project_root = resolve_project_root_from_db(self.db_path)
        resolved_prefix = self._resolve_prefix(project_root, prefix=prefix, service_id=service_id)
        active_dirs, epics_dirs, archive_dirs = self._collect_scan_roots(project_root)
        return project_root, resolved_prefix, active_dirs, epics_dirs, archive_dirs

    def _scan_max_task_number(self, prefix, active_docs_dirs, epics_docs_dirs, archive_docs_dirs, cursor=None):
        """Scan DB tables/sequences and active/epics/archive docs for the highest numeric suffix."""
        max_num = 0
        id_rx = re.compile(rf"(?<![A-Za-z0-9]){re.escape(prefix)}[-_](\d+)(?![A-Za-z0-9])", re.IGNORECASE)
        entry_rx = re.compile(rf"^{re.escape(prefix)}[-_](\d+)(?:$|[^0-9])", re.IGNORECASE)

        def _as_list(val):
            if not val:
                return []
            if isinstance(val, str):
                return [val]
            return list(val)

        # 1. Scan DB tasks, task_artifacts, and monotonic high-water sequence
        sql_tasks = "SELECT task_id FROM tasks UNION SELECT task_id FROM task_artifacts;"
        sql_seq = "SELECT last_number FROM task_id_sequences WHERE UPPER(prefix) = UPPER(?);"
        if cursor is not None:
            rows_db = cursor.execute(sql_tasks).fetchall()
            seq_rows = cursor.execute(sql_seq, (prefix,)).fetchall()
        else:
            rows_db = self.run_query(sql_tasks)
            seq_rows = self.run_query(sql_seq, (prefix,))

        for r in rows_db:
            if r[0]:
                match = id_rx.search(r[0])
                if match:
                    max_num = max(max_num, int(match.group(1)))
        for r in seq_rows:
            if r[0] is not None:
                max_num = max(max_num, int(r[0]))

        # 2. Scan active tasks filesystem
        for active_dir in _as_list(active_docs_dirs):
            if os.path.exists(active_dir):
                for folder in os.listdir(active_dir):
                    match = id_rx.search(folder)
                    if match:
                        max_num = max(max_num, int(match.group(1)))

        # 3. Scan epic folders and decomposed epic task specs (<epics>/<epic>/tasks/*.md)
        for epics_dir in _as_list(epics_docs_dirs):
            if os.path.exists(epics_dir):
                for epic_folder in os.listdir(epics_dir):
                    ep_match = entry_rx.match(epic_folder)
                    if ep_match:
                        max_num = max(max_num, int(ep_match.group(1)))
                    tasks_dir = os.path.join(epics_dir, epic_folder, "tasks")
                    if not os.path.isdir(tasks_dir):
                        continue
                    for fname in os.listdir(tasks_dir):
                        if not fname.endswith(".md"):
                            continue
                        match = entry_rx.match(fname)
                        if match:
                            max_num = max(max_num, int(match.group(1)))

        # 4. Scan archived task folders and .md files recursively (ignore unrelated logs/assets)
        for archive_dir in _as_list(archive_docs_dirs):
            if os.path.exists(archive_dir):
                for _root, dirs, files in os.walk(archive_dir):
                    for entry in dirs:
                        match = entry_rx.match(entry)
                        if match:
                            max_num = max(max_num, int(match.group(1)))
                    for fname in files:
                        if not fname.endswith(".md"):
                            continue
                        match = entry_rx.match(fname)
                        if match:
                            max_num = max(max_num, int(match.group(1)))

        return max_num

    @staticmethod
    def _bump_sequence_cursor(cur, prefix, number):
        cur.execute(
            """
            INSERT INTO task_id_sequences (prefix, last_number, updated_at)
            VALUES (UPPER(?), ?, CURRENT_TIMESTAMP)
            ON CONFLICT(prefix) DO UPDATE SET
                last_number = MAX(task_id_sequences.last_number, excluded.last_number),
                updated_at = CURRENT_TIMESTAMP;
            """,
            (prefix, int(number)),
        )

    def get_next_task_id(self, count=1, claim=False, prefix=None, service_id=None):
        """Calculate (and optionally atomically claim) the next free <PREFIX>-<N> ID(s)."""
        count = int(count)
        if count < 1:
            raise ValueError("count must be >= 1")

        _project_root, resolved_prefix, active_dirs, epics_dirs, archive_dirs = (
            self._resolve_tracker_and_docs_dirs(prefix=prefix, service_id=service_id)
        )

        if claim:
            conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
            try:
                conn.execute("PRAGMA busy_timeout = 30000;")
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.cursor()
                max_num = self._scan_max_task_number(
                    resolved_prefix, active_dirs, epics_dirs, archive_dirs, cursor=cur
                )
                start_num = max_num + 1
                end_num = start_num + count - 1
                self._bump_sequence_cursor(cur, resolved_prefix, end_num)
                conn.execute("COMMIT;")
            except Exception:
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()
        else:
            max_num = self._scan_max_task_number(
                resolved_prefix, active_dirs, epics_dirs, archive_dirs
            )
            start_num = max_num + 1

        task_ids = [f"{resolved_prefix}-{start_num + i}" for i in range(count)]
        return {
            "status": "success",
            "prefix": resolved_prefix,
            "next_task_id": task_ids[0],
            "next_number": start_num,
            "task_ids": task_ids,
            "claimed": bool(claim),
        }

    def create_item(
        self,
        item_type="task",
        title="",
        parent_id="",
        prefix="",
        service_id="",
        status="planned",
        track="full",
        external_key="",
        wave=None,
        spec_path="",
        backlog_item_id="",
        accountable_human="",
        owner_role="",
        task_id="",
    ):
        """Atomically allocate an ID (or validate an explicit one) and insert a unified work item into tasks."""
        norm_type = str(item_type or "task").strip().lower()
        if norm_type not in VALID_ITEM_TYPES:
            raise ValueError(f"Invalid item_type '{item_type}'. Expected one of: {', '.join(VALID_ITEM_TYPES)}")
        norm_status = str(status or "planned").strip().lower()
        if norm_status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status '{status}'. Expected one of: {', '.join(VALID_TASK_STATUSES)}")
        clean_parent = validate_safe_identifier(parent_id, "parent_id") if str(parent_id or "").strip() else ""
        clean_explicit_id = validate_safe_identifier(task_id, "task_id") if str(task_id or "").strip() else ""

        project_root = resolve_project_root_from_db(self.db_path)
        active_dirs, epics_dirs, archive_dirs = self._collect_scan_roots(project_root)

        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout = 30000;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.cursor()

            if clean_parent:
                p_row = cur.execute("SELECT task_id FROM tasks WHERE task_id = ? LIMIT 1;", (clean_parent,)).fetchone()
                if not p_row:
                    raise ValueError(f"Parent item '{clean_parent}' does not exist in state.db.")

            if clean_explicit_id:
                dup = cur.execute("SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;", (clean_explicit_id,)).fetchone()
                if dup:
                    raise ValueError(f"Task '{clean_explicit_id}' already exists in state.db.")
                allocated_id = clean_explicit_id
                exp_pref, exp_num = self._extract_prefix_from_id(allocated_id)
                resolved_prefix = exp_pref or self._resolve_prefix(
                    project_root, prefix=prefix, service_id=service_id, parent_id=clean_parent, cursor=cur
                )
                if exp_pref and exp_num is not None:
                    self._bump_sequence_cursor(cur, exp_pref, exp_num)
            else:
                resolved_prefix = self._resolve_prefix(
                    project_root, prefix=prefix, service_id=service_id, parent_id=clean_parent, cursor=cur
                )
                max_num = self._scan_max_task_number(
                    resolved_prefix, active_dirs, epics_dirs, archive_dirs, cursor=cur
                )
                next_num = max_num + 1
                allocated_id = f"{resolved_prefix}-{next_num}"
                self._bump_sequence_cursor(cur, resolved_prefix, next_num)

            cur.execute(
                """
                INSERT INTO tasks (
                    task_id, branch_name, current_phase, status, track,
                    accountable_human, owner_role, sdd_spec_id,
                    item_type, parent_id, title, service_id, external_key,
                    wave, spec_path, backlog_item_id, created_at, updated_at
                )
                VALUES (?, '', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
                """,
                (
                    allocated_id,
                    norm_status,
                    str(track or "full").strip() or "full",
                    str(accountable_human or "").strip(),
                    str(owner_role or "").strip(),
                    str(spec_path or "").strip(),
                    norm_type,
                    clean_parent,
                    str(title or "").strip(),
                    str(service_id or "").strip(),
                    str(external_key or "").strip(),
                    int(wave) if wave is not None else None,
                    str(spec_path or "").strip(),
                    str(backlog_item_id or "").strip(),
                ),
            )
            cur.execute(
                "INSERT INTO task_phase_history (task_id, phase, entered_at) VALUES (?, 0, CURRENT_TIMESTAMP);",
                (allocated_id,),
            )
            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

        return {
            "status": "success",
            "task_id": allocated_id,
            "prefix": resolved_prefix,
            "item_type": norm_type,
            "parent_id": clean_parent,
            "item_status": norm_status,
            "title": str(title or "").strip(),
            "service_id": str(service_id or "").strip(),
            "external_key": str(external_key or "").strip(),
            "wave": int(wave) if wave is not None else None,
            "spec_path": str(spec_path or "").strip(),
            "backlog_item_id": str(backlog_item_id or "").strip(),
        }

    def create_children(
        self,
        parent_id,
        items,
        default_status="planned",
        default_prefix="",
        default_service_id="",
        track="full",
        accountable_human="",
        owner_role="",
    ):
        """Atomically allocate IDs, insert child items linked to parent_id, and record dependency relations."""
        clean_parent = validate_safe_identifier(parent_id, "parent_id")
        if not isinstance(items, list) or not items:
            raise ValueError("items must be a non-empty list of child specs.")
        norm_def_status = str(default_status or "planned").strip().lower()
        if norm_def_status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid default_status '{default_status}'.")

        project_root = resolve_project_root_from_db(self.db_path)
        active_dirs, epics_dirs, archive_dirs = self._collect_scan_roots(project_root)

        created = []
        created_relations = []

        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout = 30000;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.cursor()

            p_row = cur.execute(
                "SELECT service_id, accountable_human, track FROM tasks WHERE task_id = ? LIMIT 1;",
                (clean_parent,),
            ).fetchone()
            if not p_row:
                raise ValueError(f"Parent item '{clean_parent}' does not exist in state.db.")
            parent_svc = str(p_row[0] or "").strip()
            parent_owner = str(accountable_human or p_row[1] or "").strip()
            parent_track = str(track or p_row[2] or "full").strip() or "full"

            prefix_cursor = {}
            index_to_id = {}

            for idx, raw_item in enumerate(items):
                if not isinstance(raw_item, dict):
                    raise ValueError(f"Child item at index {idx} must be a dict.")
                c_type = str(raw_item.get("item_type") or "task").strip().lower()
                if c_type not in VALID_ITEM_TYPES:
                    raise ValueError(f"Invalid child item_type '{c_type}' at index {idx}.")
                c_status = str(raw_item.get("status") or norm_def_status).strip().lower()
                if c_status not in VALID_TASK_STATUSES:
                    raise ValueError(f"Invalid child status '{c_status}' at index {idx}.")
                c_svc = str(raw_item.get("service_id") or default_service_id or parent_svc).strip()
                c_pref_arg = str(raw_item.get("prefix") or default_prefix or "").strip()
                c_explicit_id = (
                    validate_safe_identifier(raw_item["task_id"], "task_id")
                    if str(raw_item.get("task_id") or "").strip()
                    else ""
                )

                if c_explicit_id:
                    dup = cur.execute("SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;", (c_explicit_id,)).fetchone()
                    if dup:
                        raise ValueError(f"Task '{c_explicit_id}' already exists in state.db.")
                    allocated_id = c_explicit_id
                    exp_pref, exp_num = self._extract_prefix_from_id(allocated_id)
                    resolved_prefix = exp_pref or self._resolve_prefix(
                        project_root, prefix=c_pref_arg, service_id=c_svc, parent_id=clean_parent, cursor=cur
                    )
                    if exp_pref and exp_num is not None:
                        cur_max = prefix_cursor.get(
                            exp_pref,
                            self._scan_max_task_number(exp_pref, active_dirs, epics_dirs, archive_dirs, cursor=cur),
                        )
                        prefix_cursor[exp_pref] = max(cur_max, exp_num)
                else:
                    resolved_prefix = self._resolve_prefix(
                        project_root, prefix=c_pref_arg, service_id=c_svc, parent_id=clean_parent, cursor=cur
                    )
                    if resolved_prefix not in prefix_cursor:
                        prefix_cursor[resolved_prefix] = self._scan_max_task_number(
                            resolved_prefix, active_dirs, epics_dirs, archive_dirs, cursor=cur
                        )
                    prefix_cursor[resolved_prefix] += 1
                    allocated_id = f"{resolved_prefix}-{prefix_cursor[resolved_prefix]}"

                index_to_id[idx] = allocated_id
                c_title = str(raw_item.get("title") or "").strip()
                c_ext = str(raw_item.get("external_key") or "").strip()
                c_wave = int(raw_item["wave"]) if raw_item.get("wave") is not None else None
                c_spec = str(raw_item.get("spec_path") or "").strip()
                c_bl = str(raw_item.get("backlog_item_id") or "").strip()
                c_track = str(raw_item.get("track") or parent_track).strip() or "full"

                cur.execute(
                    """
                    INSERT INTO tasks (
                        task_id, branch_name, current_phase, status, track,
                        accountable_human, owner_role, sdd_spec_id,
                        item_type, parent_id, title, service_id, external_key,
                        wave, spec_path, backlog_item_id, created_at, updated_at
                    )
                    VALUES (?, '', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
                    """,
                    (
                        allocated_id,
                        c_status,
                        c_track,
                        parent_owner,
                        str(owner_role or "").strip(),
                        c_spec,
                        c_type,
                        clean_parent,
                        c_title,
                        c_svc,
                        c_ext,
                        c_wave,
                        c_spec,
                        c_bl,
                    ),
                )
                cur.execute(
                    "INSERT INTO task_phase_history (task_id, phase, entered_at) VALUES (?, 0, CURRENT_TIMESTAMP);",
                    (allocated_id,),
                )
                created.append({
                    "task_id": allocated_id,
                    "prefix": resolved_prefix,
                    "item_type": c_type,
                    "parent_id": clean_parent,
                    "status": c_status,
                    "title": c_title,
                    "service_id": c_svc,
                    "external_key": c_ext,
                    "wave": c_wave,
                    "spec_path": c_spec,
                })

            for pref, last_n in prefix_cursor.items():
                self._bump_sequence_cursor(cur, pref, last_n)

            for idx, raw_item in enumerate(items):
                deps = raw_item.get("depends_on") or []
                if isinstance(deps, (str, int)):
                    deps = [deps]
                src_id = index_to_id[idx]
                for dep_ref in deps:
                    if isinstance(dep_ref, int) or (isinstance(dep_ref, str) and dep_ref.isdigit()):
                        dep_idx = int(dep_ref)
                        if dep_idx not in index_to_id:
                            raise ValueError(f"Invalid depends_on index '{dep_ref}' for child {idx}.")
                        tgt_id = index_to_id[dep_idx]
                    else:
                        tgt_id = validate_safe_identifier(str(dep_ref), "target_id")
                        t_row = cur.execute("SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;", (tgt_id,)).fetchone()
                        if not t_row:
                            raise ValueError(f"Dependency target '{tgt_id}' does not exist in state.db.")
                    if src_id == tgt_id:
                        raise ValueError(f"Self-dependency on '{src_id}' is forbidden.")
                    cur.execute(
                        "INSERT OR IGNORE INTO task_relations (source_id, target_id, relation_type) VALUES (?, ?, 'depends_on');",
                        (src_id, tgt_id),
                    )
                    created_relations.append({"source_id": src_id, "target_id": tgt_id, "relation_type": "depends_on"})

            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

        return {
            "status": "success",
            "parent_id": clean_parent,
            "created_count": len(created),
            "items": created,
            "relations": created_relations,
        }

    def link_relation(self, source_id, target_id, relation_type="depends_on"):
        """Create a directional relation edge between two existing work items."""
        src = validate_safe_identifier(source_id, "source_id")
        tgt = validate_safe_identifier(target_id, "target_id")
        rel = str(relation_type or "depends_on").strip().lower()
        if rel not in VALID_RELATION_TYPES:
            raise ValueError(f"Invalid relation_type '{relation_type}'. Expected: {', '.join(VALID_RELATION_TYPES)}")
        if src == tgt:
            raise ValueError(f"Cannot link item '{src}' to itself.")

        self.connect()
        try:
            cur = self.conn.cursor()
            for check_id in (src, tgt):
                if not cur.execute("SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;", (check_id,)).fetchone():
                    raise ValueError(f"Task '{check_id}' does not exist in state.db.")
            cur.execute(
                "INSERT OR IGNORE INTO task_relations (source_id, target_id, relation_type) VALUES (?, ?, ?);",
                (src, tgt, rel),
            )
            self.conn.commit()
        finally:
            self.close()
        return {"status": "success", "source_id": src, "target_id": tgt, "relation_type": rel}

    def reparent_item(self, task_id, new_parent_id=""):
        """Move a work item to a new parent_id (or detach when empty) with cycle detection."""
        tid = self._require_initialized_task(task_id)
        new_p = validate_safe_identifier(new_parent_id, "new_parent_id") if str(new_parent_id or "").strip() else ""
        if new_p == tid:
            raise ValueError(f"Item '{tid}' cannot be its own parent.")

        self.connect()
        try:
            cur = self.conn.cursor()
            if new_p:
                if not cur.execute("SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;", (new_p,)).fetchone():
                    raise ValueError(f"New parent '{new_p}' does not exist in state.db.")
                # Cycle guard: walk ancestors of new_p
                visited = {tid}
                cursor_id = new_p
                while cursor_id:
                    if cursor_id in visited:
                        raise ValueError(f"Reparenting '{tid}' under '{new_p}' would introduce a hierarchy cycle.")
                    visited.add(cursor_id)
                    row = cur.execute("SELECT parent_id FROM tasks WHERE task_id = ? LIMIT 1;", (cursor_id,)).fetchone()
                    cursor_id = str(row[0] or "").strip() if row else ""
            cur.execute("UPDATE tasks SET parent_id = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;", (new_p, tid))
            self.conn.commit()
        finally:
            self.close()
        return {"status": "success", "task_id": tid, "parent_id": new_p}

    def cancel_item(self, task_id, reason=""):
        """Mark a work item as cancelled without rolling back monotonic ID sequences."""
        tid = self._require_initialized_task(task_id)
        self.run_query(
            "UPDATE tasks SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;",
            (tid,),
            commit=True,
        )
        return {"status": "success", "task_id": tid, "item_status": "cancelled", "reason": str(reason or "").strip()}

    def get_item_tree(self, root_id):
        """Return recursive hierarchy tree and task_relations for a work item."""
        rid = self._require_initialized_task(root_id)
        all_rows = self.run_query(
            "SELECT task_id, branch_name, current_phase, status, "
            "COALESCE(NULLIF(item_type, ''), 'task'), COALESCE(parent_id, ''), "
            "COALESCE(title, ''), COALESCE(service_id, ''), COALESCE(external_key, ''), "
            "wave, COALESCE(spec_path, ''), COALESCE(backlog_item_id, '') "
            "FROM tasks ORDER BY created_at ASC, task_id ASC;"
        ) or []
        rel_rows = self.run_query(
            "SELECT source_id, target_id, relation_type FROM task_relations ORDER BY id ASC;"
        ) or []

        nodes = {}
        children_map = {}
        for r in all_rows:
            node = {
                "task_id": r[0],
                "branch_name": r[1] or "",
                "current_phase": r[2],
                "status": r[3] or "active",
                "item_type": r[4],
                "parent_id": r[5],
                "title": r[6],
                "service_id": r[7],
                "external_key": r[8],
                "wave": r[9],
                "spec_path": r[10],
                "backlog_item_id": r[11],
                "depends_on": [],
                "blocks": [],
                "children": [],
            }
            nodes[r[0]] = node
            if r[5]:
                children_map.setdefault(r[5], []).append(r[0])

        for src, tgt, rtype in rel_rows:
            if src in nodes and rtype == "depends_on":
                nodes[src]["depends_on"].append(tgt)
            if src in nodes and rtype == "blocks":
                nodes[src]["blocks"].append(tgt)
            if tgt in nodes and rtype == "depends_on":
                nodes[tgt]["blocks"].append(src)

        def _build(nid, seen=None):
            seen = set(seen or set())
            if nid in seen:
                return dict(nodes[nid], children=[])
            seen.add(nid)
            out = dict(nodes[nid])
            out["children"] = [_build(cid, seen) for cid in children_map.get(nid, []) if cid in nodes]
            return out

        return {"status": "success", "root": _build(rid)}

    def _collect_all_prefixes(self, project_root, epics_dirs=None):
        """Collect all configured, sequenced, persisted, and epic-file task ID prefixes for multi-prefix collision checks."""
        seen = []

        def _add(p):
            clean = str(p or "").strip().upper()
            if clean and clean != "EPIC" and _PREFIX_TOKEN_RE.match(clean) and clean not in seen:
                seen.append(clean)

        try:
            from load_config import get_all_configured_prefixes
            for p in get_all_configured_prefixes(project_root):
                _add(p)
        except (ImportError, OSError, ValueError):
            _add("NGP")

        try:
            seq_rows = self.run_query("SELECT prefix FROM task_id_sequences;") or []
            for r in seq_rows:
                _add(r[0])
            task_rows = self.run_query("SELECT task_id FROM tasks;") or []
            for r in task_rows:
                pref, _ = self._extract_prefix_from_id(r[0])
                if pref:
                    _add(pref)
        except sqlite3.Error:
            pass

        for epics_dir in (epics_dirs or []):
            if not os.path.isdir(epics_dir):
                continue
            for epic_folder in os.listdir(epics_dir):
                tasks_dir = os.path.join(epics_dir, epic_folder, "tasks")
                if not os.path.isdir(tasks_dir):
                    continue
                for fname in os.listdir(tasks_dir):
                    if not fname.endswith(".md"):
                        continue
                    m = re.match(r"^([A-Z][A-Z0-9]{1,9})[-_]\d+(?:$|[^0-9])", fname, re.IGNORECASE)
                    if m:
                        _add(m.group(1))

        if not seen:
            seen.append("NGP")
        return seen

    def check_id_collisions(self, prefixes=None):
        """Stateless check for duplicate task IDs across root and polyrepo docs/{epics,active,archive}."""
        project_root = resolve_project_root_from_db(self.db_path)
        active_dirs, epics_dirs, archive_dirs = self._collect_scan_roots(project_root)

        if prefixes:
            prefixes_to_check = []
            for p in prefixes:
                norm_p = self._normalize_prefix_token(p)
                if norm_p not in prefixes_to_check:
                    prefixes_to_check.append(norm_p)
        else:
            prefixes_to_check = self._collect_all_prefixes(project_root, epics_dirs=epics_dirs)

        rx_map = {
            p: re.compile(rf"^{re.escape(p)}[-_](\d+)(?=$|[^0-9])(.*)$", re.IGNORECASE)
            for p in prefixes_to_check
        }

        def _parse_id_and_slug(name):
            stem = name[:-3] if name.lower().endswith(".md") else name
            for p, rx in rx_map.items():
                match = rx.match(stem)
                if match:
                    tid = f"{p}-{int(match.group(1))}"
                    norm_slug = re.sub(r"[\W_]+", "_", match.group(2).lower()).strip("_")
                    return tid, norm_slug
            return None, ""

        epic_groups = {}
        epic_entries = {}
        for epics_dir in epics_dirs:
            if not os.path.isdir(epics_dir):
                continue
            for epic_folder in sorted(os.listdir(epics_dir)):
                epic_full = os.path.join(epics_dir, epic_folder)
                if not os.path.isdir(epic_full):
                    continue
                ep_tid, ep_slug = _parse_id_and_slug(epic_folder)
                if ep_tid:
                    ep_rel = os.path.relpath(epic_full, project_root).replace("\\", "/")
                    epic_groups.setdefault(ep_tid, []).append(ep_rel)
                    epic_entries.setdefault(ep_tid, []).append((ep_slug, ep_rel))
                tasks_dir = os.path.join(epic_full, "tasks")
                if not os.path.isdir(tasks_dir):
                    continue
                for fname in sorted(os.listdir(tasks_dir)):
                    if not fname.endswith(".md"):
                        continue
                    tid, slug = _parse_id_and_slug(fname)
                    if tid:
                        rel = os.path.relpath(os.path.join(tasks_dir, fname), project_root).replace("\\", "/")
                        epic_groups.setdefault(tid, []).append(rel)
                        epic_entries.setdefault(tid, []).append((slug, rel))

        active_groups = {}
        for active_dir in active_dirs:
            if not os.path.isdir(active_dir):
                continue
            for entry in sorted(os.listdir(active_dir)):
                full_p = os.path.join(active_dir, entry)
                if not os.path.isdir(full_p):
                    continue
                tid, _ = _parse_id_and_slug(entry)
                if tid:
                    rel = os.path.relpath(full_p, project_root).replace("\\", "/")
                    active_groups.setdefault(tid, []).append(rel)

        archive_entries = {}
        for archive_dir in archive_dirs:
            if not os.path.isdir(archive_dir):
                continue
            for root, dirs, files in os.walk(archive_dir):
                for d in sorted(dirs):
                    tid, slug = _parse_id_and_slug(d)
                    if tid:
                        rel = os.path.relpath(os.path.join(root, d), project_root).replace("\\", "/")
                        archive_entries.setdefault(tid, []).append((slug, rel))
                for fname in sorted(files):
                    if not fname.endswith(".md"):
                        continue
                    tid, slug = _parse_id_and_slug(fname)
                    if tid:
                        rel = os.path.relpath(os.path.join(root, fname), project_root).replace("\\", "/")
                        archive_entries.setdefault(tid, []).append((slug, rel))

        collisions = []
        for tid in sorted(epic_groups):
            locs = sorted(epic_groups[tid])
            if len(locs) > 1:
                collisions.append({"task_id": tid, "kind": "epic_duplicate", "locations": locs})
        for tid in sorted(active_groups):
            locs = sorted(active_groups[tid])
            if len(locs) > 1:
                collisions.append({"task_id": tid, "kind": "active_duplicate", "locations": locs})
        for tid in sorted(epic_entries):
            arch_items = archive_entries.get(tid)
            if not arch_items:
                continue
            ep_items = epic_entries[tid]
            conflict_ep = [
                e_rel for e_slug, e_rel in ep_items
                if any(e_slug != a_slug for a_slug, _ in arch_items)
            ]
            conflict_arch = [
                a_rel for a_slug, a_rel in arch_items
                if any(e_slug != a_slug for e_slug, _ in ep_items)
            ]
            if conflict_ep and conflict_arch:
                collisions.append({
                    "task_id": tid,
                    "kind": "archive_epic_collision",
                    "locations": sorted(set(conflict_ep + conflict_arch)),
                })

        return {
            "status": "success" if not collisions else "collision_detected",
            "prefixes_checked": prefixes_to_check,
            "collisions_count": len(collisions),
            "collisions": collisions,
        }

    def get_analytics_stats(self):
        """Calculate SDLC performance, CISO security and defect analytics from SQLite database."""
        planning_placeholders = ", ".join("?" for _ in PLANNING_TASK_STATUSES)
        total_tasks = self.run_query(
            f"SELECT COUNT(*) FROM tasks WHERE LOWER(COALESCE(status, 'active')) NOT IN ({planning_placeholders});",
            PLANNING_TASK_STATUSES,
            fetch_all=False,
        )[0]
        completed_tasks = self.run_query(
            f"SELECT COUNT(*) FROM tasks WHERE (current_phase = 4 OR status = 'completed') "
            f"AND LOWER(COALESCE(status, 'active')) NOT IN ({planning_placeholders});",
            PLANNING_TASK_STATUSES,
            fetch_all=False,
        )[0]
        planned_items = self.run_query(
            f"SELECT COUNT(*) FROM tasks WHERE LOWER(COALESCE(status, 'active')) IN ({planning_placeholders});",
            PLANNING_TASK_STATUSES,
            fetch_all=False,
        )[0]
        epics_count = self.run_query(
            "SELECT COUNT(*) FROM tasks WHERE LOWER(COALESCE(item_type, 'task')) = 'epic';",
            fetch_all=False,
        )[0]
        open_defects = self.run_query("SELECT COUNT(*) FROM defects WHERE status = 'open';", fetch_all=False)[0]
        resolved_defects = self.run_query("SELECT COUNT(*) FROM defects WHERE status = 'resolved';", fetch_all=False)[0]
        open_vulnerabilities = self.run_query("SELECT COUNT(*) FROM vulnerabilities WHERE status = 'open';", fetch_all=False)[0]
        mitigated_vulnerabilities = self.run_query("SELECT COUNT(*) FROM vulnerabilities WHERE status = 'mitigated';", fetch_all=False)[0]
        total_handoffs = self.run_query("SELECT COUNT(*) FROM handoffs;", fetch_all=False)[0]

        # Hotspot files calculation
        hotspots = self.run_query("""
            SELECT file_path, COUNT(*) as cnt 
            FROM (
                SELECT file_path FROM defects 
                UNION ALL 
                SELECT file_path FROM vulnerabilities
            ) 
            GROUP BY file_path ORDER BY cnt DESC LIMIT 5;
        """)

        return {
            "status": "success",
            "sdlc_analytics": {
                "total_tasks": total_tasks,
                "completed_tasks": completed_tasks,
                "planned_items": planned_items,
                "epics_count": epics_count,
                "completion_rate_percent": round((completed_tasks / total_tasks * 100) if total_tasks > 0 else 100.0, 1),
                "open_defects": open_defects,
                "resolved_defects": resolved_defects,
                "open_vulnerabilities": open_vulnerabilities,
                "mitigated_vulnerabilities": mitigated_vulnerabilities,
                "total_agent_handoffs": total_handoffs,
                "hotspot_files": [{"file": h[0], "issues": h[1]} for h in hotspots]
            }
        }

    def export_html_dashboard(self, output_path=None):
        """Generate interactive Enterprise SDLC Analytics Dashboard with Drill-Down Explorer & Chart.js."""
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
                "artifact_dir": art_dir
            })

        if not output_path:
            db_dir = os.path.dirname(self.db_path)
            output_path = os.path.join(db_dir, "reports", "sdlc_dashboard.html")
            
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        
        tasks_data_serialized = json.dumps(all_tasks_json, ensure_ascii=False)
        hotspots_serialized = json.dumps(stats["hotspot_files"], ensure_ascii=False)

        dora_stats = {"lead_time_hours": 0.0, "deployment_frequency_per_week": 0.0, "change_failure_rate_pct": 0.0, "mttr_hours": 0.0}
        sdd_stats = {"sdd_task_ratio_pct": 100.0}
        spof_count = 0
        try:
            from metrics_exporter import compute_metrics
            proj_dir = os.path.dirname(os.path.dirname(os.path.abspath(self.db_path)))
            m_data = compute_metrics(project_root=proj_dir, db_path=self.db_path)
            dora_stats = m_data.get("dora", dora_stats)
            sdd_stats = m_data.get("sdd", sdd_stats)
            spof_count = m_data.get("competency", {}).get("spof_count", 0)
        except (ImportError, OSError, sqlite3.Error) as exc:
            print(f"Warning: Could not compute dashboard metrics: {exc}", file=sys.stderr)

        html_content = f"""<!DOCTYPE html>
<html lang="ru">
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
            <div class="card-title">Всего задач SDLC</div>
            <div class="card-value val-blue">{stats['total_tasks']}</div>
        </div>
        <div class="card">
            <div class="card-title">Завершено задач</div>
            <div class="card-value val-green">{stats['completed_tasks']} ({stats['completion_rate_percent']}%)</div>
        </div>
        <div class="card">
            <div class="card-title">Дефекты QA (Открытые / Закрытые)</div>
            <div class="card-value val-red">{stats['open_defects']} <span style="font-size: 20px; color: var(--accent-green);">/ {stats['resolved_defects']}</span></div>
        </div>
        <div class="card">
            <div class="card-title">CISO Уязвимости (Открытые / Смягченные)</div>
            <div class="card-value val-purple">{stats['open_vulnerabilities']} <span style="font-size: 20px; color: var(--accent-green);">/ {stats['mitigated_vulnerabilities']}</span></div>
        </div>
        <div class="card">
            <div class="card-title">Передачи Handoffs</div>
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
        <input type="text" id="searchInput" placeholder="🔍 Поиск по ID задачи или ветке..." style="flex: 1;" onkeyup="filterTasks()">
        <select id="phaseFilter" onchange="filterTasks()">
            <option value="all">Все фазы (Phase 0-4)</option>
            <option value="0">Phase 0 (Purpose)</option>
            <option value="1">Phase 1 (PRD / Design)</option>
            <option value="2">Phase 2 (Plan)</option>
            <option value="3">Phase 3 (Coding)</option>
            <option value="4">Phase 4 (Verify / QA)</option>
        </select>
        <select id="statusFilter" onchange="filterTasks()">
            <option value="all">Все статусы</option>
            <option value="active">Active (В работе)</option>
            <option value="completed">Completed (Завершено)</option>
        </select>
    </div>

    <h2>📋 Реестр задач SDLC (Кликните для деталей)</h2>
    <table id="tasksTable">
        <thead>
            <tr>
                <th>Feature ID</th>
                <th>Git Branch</th>
                <th>Текущая Фаза</th>
                <th>Статус</th>
                <th>Дефекты QA</th>
                <th>CISO Уязвимости</th>
                <th>Действия</th>
            </tr>
        </thead>
        <tbody id="tasksTableBody">
            <!-- Dynamic rows -->
        </tbody>
    </table>

    <div style="margin-top: 32px;">
        <h2>🔥 Hotspot File Radar (Проблемные файлы кодовой базы)</h2>
        <table>
            <thead>
                <tr>
                    <th>Файл кодовой базы</th>
                    <th>Всего найдов QA & CISO</th>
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
                <h2 id="modalTitle" style="margin:0; font-size: 18px;">Детали задачи</h2>
                <span class="close-btn" onclick="closeModal()">&times;</span>
            </div>
            <div class="modal-body">
                <div class="tabs">
                    <div class="tab active" onclick="switchTab('timeline')">Handoff Timeline</div>
                    <div class="tab" onclick="switchTab('ciso')">CISO Security</div>
                    <div class="tab" onclick="switchTab('qa')">QA Defects</div>
                    <div class="tab" onclick="switchTab('artifacts')">Artifacts</div>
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

        function renderTable(tasks) {{
            const tbody = document.getElementById('tasksTableBody');
            tbody.innerHTML = '';
            tasks.forEach(t => {{
                const tr = document.createElement('tr');
                tr.onclick = () => openModal(t);
                tr.innerHTML = `
                    <td><strong>${{t.task_id}}</strong></td>
                    <td><code>${{t.branch_name}}</code></td>
                    <td><span class="badge badge-phase">Phase ${{t.current_phase}}</span></td>
                    <td>${{t.status === 'completed' ? '<span class="badge badge-resolved">Completed</span>' : '<span class="badge badge-phase">Active</span>'}}</td>
                    <td>${{t.open_defects > 0 ? `<span class="badge badge-open">${{t.open_defects}} Open</span>` : '<span style="color:#86efac;">0 Open</span>'}} (${{t.resolved_defects}} Fixed)</td>
                    <td>${{t.open_vulns > 0 ? `<span class="badge badge-open">${{t.open_vulns}} Open</span>` : '<span style="color:#86efac;">0 Open</span>'}} (${{t.mitigated_vulns}} Mitigated)</td>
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
                tr.innerHTML = `<td><code>${{h.file}}</code></td><td><strong style="color:#f87171;">${{h.issues}} уязвимостей/багов</strong></td>`;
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
            document.getElementById('modalTitle').innerText = `Детали задачи: ${{task.task_id}} (${{task.branch_name}})`;
            document.getElementById('modalBackdrop').style.display = 'flex';
            switchTab('timeline');
        }}

        function closeModal() {{
            document.getElementById('modalBackdrop').style.display = 'none';
        }}

        function switchTab(tabName) {{
            activeTab = tabName;
            document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            event.target.classList.add('active');

            const content = document.getElementById('tabContent');
            if (!currentModalTask) return;

            if (tabName === 'timeline') {{
                let html = '<h4>Лента передачи контекста между ИИ-агентами (Handoff Timeline)</h4><ul>';
                currentModalTask.handoffs_list.forEach(h => {{
                    html += `<li><strong>${{h.timestamp}}</strong>: <code>${{h.sender}}</code> ➔ <code>${{h.recipient}}</code> (Action: <i>${{h.action}}</i>)</li>`;
                }});
                html += '</ul>';
                content.innerHTML = html;
            }} else if (tabName === 'ciso') {{
                let html = '<h4>Статус CISO Уязвимостей Безопасности</h4>';
                if (currentModalTask.vulns_list.length === 0) {{
                    html += '<p style="color:#86efac;">Уязвимостей не обнаружено.</p>';
                }} else {{
                    html += '<ul>';
                    currentModalTask.vulns_list.forEach(v => {{
                        html += `<li><strong style="color:#f87171;">[${{v.severity.toUpperCase()}}]</strong> <code>${{v.file_path}}:${{v.line_number}}</code> - ${{v.description}} (Status: <b>${{v.status}}</b>)</li>`;
                    }});
                    html += '</ul>';
                }}
                content.innerHTML = html;
            }} else if (tabName === 'qa') {{
                let html = '<h4>Реестр дефектов QA</h4>';
                if (currentModalTask.defects_list.length === 0) {{
                    html += '<p style="color:#86efac;">Дефектов не найдено.</p>';
                }} else {{
                    html += '<ul>';
                    currentModalTask.defects_list.forEach(d => {{
                        html += `<li><code>${{d.file_path}}:${{d.line_number}}</code> - ${{d.description}} (Status: <b>${{d.status}}</b>)</li>`;
                    }});
                    html += '</ul>';
                }}
                content.innerHTML = html;
            }} else if (tabName === 'artifacts') {{
                content.innerHTML = `<h4>Артефакты задачи</h4><p>Директория артефактов: <code>${{currentModalTask.artifact_dir}}</code></p>`;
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



def record_triage_test_outcome(
    project_root,
    test_id,
    status,
    tier="unit",
    duration_ms=0,
):
    """Best-effort recording of triage test outcomes into existing state.db for flaky tracking."""
    try:
        import subprocess
        root = os.path.abspath(project_root or os.getcwd())
        db_path = resolve_db_path(project_root=root)
        if not os.path.isfile(db_path):
            return False

        task_id = ""
        for cand_dir in (os.getcwd(), root):
            manifest = os.path.join(cand_dir, ".ngpowers_task.json")
            if os.path.isfile(manifest):
                try:
                    with open(manifest, "r", encoding="utf-8") as mf:
                        task_id = str(json.load(mf).get("task_id") or "").strip()
                    if task_id:
                        break
                except Exception:
                    pass

        if not task_id and os.path.exists(os.path.join(root, ".git")):
            br_cp = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
            )
            if br_cp.returncode == 0 and br_cp.stdout.strip():
                task_id = extract_task_id_from_branch(br_cp.stdout.strip()) or ""

        commit_sha = ""
        if os.path.exists(os.path.join(root, ".git")):
            sha_cp = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
            )
            if sha_cp.returncode == 0:
                commit_sha = sha_cp.stdout.strip()

        db = StateDB(db_path)
        try:
            db.record_test_run(
                task_id=task_id,
                test_id=test_id,
                status=status,
                tier=tier,
                duration_ms=int(duration_ms or 0),
                commit_sha=commit_sha,
            )
        finally:
            db.close()
        return True
    except Exception:
        return False


_STATE_CLI_COMMANDS = (
    "init-task",
    "create-item",
    "create-children",
    "link-relation",
    "reparent",
    "tree",
    "cancel-item",
    "update-phase",
    "write-handoff",
    "add-defect",
    "resolve-defect",
    "add-vulnerability",
    "mitigate-vulnerability",
    "get-status",
    "get-defects",
    "get-vulnerabilities",
    "get-handoffs",
    "set-artifact-dir",
    "get-artifact-dir",
    "get-next-task-id",
    "check-id-collisions",
    "report",
    "export-feature-report",
    "stats",
    "export-dashboard",
    "record-test-run",
    "flaky-tests",
)


class _HelpfulStateParser(argparse.ArgumentParser):
    """ArgumentParser subclass providing typo suggestions and subcommand hints."""

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        if "invalid choice:" in message:
            m = re.search(r"invalid choice: '([^']+)'", message)
            if m:
                matches = difflib.get_close_matches(m.group(1), _STATE_CLI_COMMANDS, n=3, cutoff=0.45)
                if matches:
                    sys.stderr.write(f"Did you mean: {', '.join(matches)}?\n")
            sys.stderr.write(f"Available commands: {', '.join(_STATE_CLI_COMMANDS)}\n")
        else:
            sys.stderr.write("Tip: run 'ngpowers state <command> --help' for required flags.\n")
        self.exit(2)


def main():
    common_parent = argparse.ArgumentParser(add_help=False)
    common_parent.add_argument("--db", default=argparse.SUPPRESS, help="Path to SQLite database file")
    common_parent.add_argument(
        "--project-root",
        "--root",
        dest="project_root",
        default=argparse.SUPPRESS,
        help="Target project root directory",
    )
    common_parent.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output JSON (always enabled)",
    )

    parser = _HelpfulStateParser(description="Local State Manager", parents=[common_parent])
    subparsers = parser.add_subparsers(dest="command", required=True, parser_class=_HelpfulStateParser)

    p_init = subparsers.add_parser("init-task", parents=[common_parent])
    p_init.add_argument("--task", required=True)
    p_init.add_argument("--branch", default=None)
    p_init.add_argument("--track", default="full")
    p_init.add_argument("--owner", default="")
    p_init.add_argument("--role", default="")
    p_init.add_argument("--artifact-dir", default="")
    p_init.add_argument("--type", dest="item_type", default="", choices=["", *VALID_ITEM_TYPES])
    p_init.add_argument("--parent", dest="parent_id", default="")
    p_init.add_argument("--title", default="")
    p_init.add_argument("--service", dest="service_id", default="")
    p_init.add_argument("--external-key", default="")
    p_init.add_argument("--spec-path", default="")
    p_init.add_argument("--status", default="", choices=["", *VALID_TASK_STATUSES])

    p_citem = subparsers.add_parser("create-item", parents=[common_parent])
    p_citem.add_argument("--type", dest="item_type", default="task", choices=list(VALID_ITEM_TYPES))
    p_citem.add_argument("--title", default="")
    p_citem.add_argument("--parent", dest="parent_id", default="")
    p_citem.add_argument("--prefix", default="")
    p_citem.add_argument("--service", dest="service_id", default="")
    p_citem.add_argument("--status", default="planned", choices=list(VALID_TASK_STATUSES))
    p_citem.add_argument("--track", default="full")
    p_citem.add_argument("--external-key", default="")
    p_citem.add_argument("--wave", type=int, default=None)
    p_citem.add_argument("--spec-path", default="")
    p_citem.add_argument("--backlog-item-id", default="")
    p_citem.add_argument("--owner", default="")
    p_citem.add_argument("--role", default="")
    p_citem.add_argument("--task-id", default="")

    p_cchild = subparsers.add_parser("create-children", parents=[common_parent])
    p_cchild.add_argument("--parent", required=True)
    p_cchild.add_argument("--items-json", default="")
    p_cchild.add_argument("--items-file", default="")
    p_cchild.add_argument("--count", type=int, default=0)
    p_cchild.add_argument("--status", dest="default_status", default="planned", choices=list(VALID_TASK_STATUSES))
    p_cchild.add_argument("--prefix", default="")
    p_cchild.add_argument("--service", dest="service_id", default="")
    p_cchild.add_argument("--track", default="full")
    p_cchild.add_argument("--owner", default="")
    p_cchild.add_argument("--role", default="")

    p_lrel = subparsers.add_parser("link-relation", parents=[common_parent])
    p_lrel.add_argument("--source", required=True)
    p_lrel.add_argument("--target", required=True)
    p_lrel.add_argument("--type", dest="relation_type", default="depends_on", choices=list(VALID_RELATION_TYPES))

    p_rep = subparsers.add_parser("reparent", parents=[common_parent])
    p_rep.add_argument("--task", required=True)
    p_rep.add_argument("--parent", default="")

    p_tree = subparsers.add_parser("tree", parents=[common_parent])
    p_tree.add_argument("pos_task", nargs="?", default=None, help="Root item ID (positional)")
    p_tree.add_argument("--task", default=None, help="Root item ID")

    p_canc = subparsers.add_parser("cancel-item", parents=[common_parent])
    p_canc.add_argument("--task", required=True)
    p_canc.add_argument("--reason", default="")

    p_phase = subparsers.add_parser("update-phase", parents=[common_parent])
    p_phase.add_argument("--task", required=True)
    p_phase.add_argument("--phase", type=int, required=True)
    p_phase.add_argument("--status", default=None, choices=list(VALID_TASK_STATUSES), help="Optional task status (e.g. in_progress, plan_done, verify_done, completed)")

    p_hand = subparsers.add_parser("write-handoff", parents=[common_parent])
    p_hand.add_argument("--task", required=True)
    p_hand.add_argument("--from-role", required=True)
    p_hand.add_argument("--to-role", required=True)
    p_hand.add_argument("--action", required=True)
    p_hand.add_argument("--payload", required=True)

    p_def = subparsers.add_parser("add-defect", parents=[common_parent])
    p_def.add_argument("--task", required=True)
    p_def.add_argument("--file", required=True)
    p_def.add_argument("--line", type=int, required=True)
    p_def.add_argument("--desc", required=True)

    p_redef = subparsers.add_parser("resolve-defect", parents=[common_parent])
    p_redef.add_argument("--defect-id", type=int, required=True)

    p_vuln = subparsers.add_parser("add-vulnerability", parents=[common_parent])
    p_vuln.add_argument("--task", required=True)
    p_vuln.add_argument("--severity", choices=["critical", "high", "medium", "low"], default="medium")
    p_vuln.add_argument("--file", required=True)
    p_vuln.add_argument("--line", type=int, required=True)
    p_vuln.add_argument("--desc", required=True)

    p_stat = subparsers.add_parser("get-status", parents=[common_parent])
    p_stat.add_argument("pos_task", nargs="?", default=None, help="Task ID (positional)")
    p_stat.add_argument("--task", default=None, help="Task ID")

    p_getdef = subparsers.add_parser("get-defects", parents=[common_parent])
    p_getdef.add_argument("--task", required=True)
    p_getdef.add_argument("--status", choices=["open", "resolved"])

    p_getvuln = subparsers.add_parser("get-vulnerabilities", parents=[common_parent])
    p_getvuln.add_argument("--task", required=True)
    p_getvuln.add_argument("--status", choices=list(VALID_VULNERABILITY_STATUSES))

    p_gethand = subparsers.add_parser("get-handoffs", parents=[common_parent])
    p_gethand.add_argument("--task", required=True)

    p_artdir = subparsers.add_parser("set-artifact-dir", parents=[common_parent])
    p_artdir.add_argument("--task", required=True)
    p_artdir.add_argument("--dir", required=True)

    p_getartdir = subparsers.add_parser("get-artifact-dir", parents=[common_parent])
    p_getartdir.add_argument("pos_task", nargs="?", default=None, help="Task ID (positional)")
    p_getartdir.add_argument("--task", default=None, help="Task ID")

    p_nexttask = subparsers.add_parser("get-next-task-id", parents=[common_parent])
    p_nexttask.add_argument("--count", type=int, default=1, help="Number of consecutive IDs to allocate")
    p_nexttask.add_argument("--claim", action="store_true", help="Atomically claim the ID block in task_id_sequences")
    p_nexttask.add_argument("--prefix", default=None, help="Explicit tracker prefix (e.g. NGP, CMP)")
    p_nexttask.add_argument("--service", default=None, help="Component/service name for per-repo prefix resolution")

    p_col = subparsers.add_parser("check-id-collisions", parents=[common_parent])
    p_col.add_argument("--prefix", action="append", default=None, help="Optional prefix filter (repeatable)")

    p_report = subparsers.add_parser("report", parents=[common_parent])
    p_report.add_argument("pos_task", nargs="?", default=None, help="Task ID (positional)")
    p_report.add_argument("--task", default=None, help="Task ID")

    p_featreport = subparsers.add_parser("export-feature-report", parents=[common_parent])
    p_featreport.add_argument("--task", required=True)
    p_featreport.add_argument("--output", default=None, help="Output path for HTML report")

    p_mitvuln = subparsers.add_parser("mitigate-vulnerability", parents=[common_parent])
    p_mitvuln.add_argument("--id", type=int, required=True)
    p_mitvuln.add_argument("--status", choices=["mitigated", "false_positive"], default="mitigated")

    subparsers.add_parser("stats", parents=[common_parent])

    p_dash = subparsers.add_parser("export-dashboard", parents=[common_parent])
    p_dash.add_argument("--output", default=None, help="Output path for HTML report")

    p_tr = subparsers.add_parser("record-test-run", parents=[common_parent])
    p_tr.add_argument("--task", default="")
    p_tr.add_argument("--test-id", required=True)
    p_tr.add_argument("--status", choices=["passed", "failed", "skipped"], required=True)
    p_tr.add_argument("--tier", default="unit")
    p_tr.add_argument("--duration-ms", type=int, default=0)
    p_tr.add_argument("--commit", default="")

    p_fl = subparsers.add_parser("flaky-tests", parents=[common_parent])
    p_fl.add_argument("--task", default=None)
    p_fl.add_argument("--commit", default=None)

    p_bt = subparsers.add_parser("board-transition", parents=[common_parent])
    p_bt.add_argument("--task", required=True)
    p_bt.add_argument("--to", dest="to_status", required=True)
    p_bt.add_argument("--source", dest="actor_source", default="cli", choices=list(VALID_EVENT_SOURCES))
    p_bt.add_argument("--expected-version", type=int, default=None)
    p_bt.add_argument("--payload-json", default="{}")

    p_te = subparsers.add_parser("task-events", parents=[common_parent])
    p_te.add_argument("--task", default=None)
    p_te.add_argument("--after-id", type=int, default=0)
    p_te.add_argument("--source", dest="actor_source", default=None)
    p_te.add_argument("--limit", type=int, default=100)

    p_ecg = subparsers.add_parser("event-cursor-get", parents=[common_parent])
    p_ecg.add_argument("--consumer", required=True)

    p_ecs = subparsers.add_parser("event-cursor-set", parents=[common_parent])
    p_ecs.add_argument("--consumer", required=True)
    p_ecs.add_argument("--event-id", type=int, required=True)

    args = parser.parse_args()
    db_arg = getattr(args, "db", None)
    proj_root = getattr(args, "project_root", None)
    resolved_db = resolve_db_path(db_arg, project_root=proj_root)
    db = StateDB(resolved_db)
    
    try:
        if args.command == "init-task":
            branch = args.branch
            if not branch:
                try:
                    from load_config import get_target_branch
                    branch = get_target_branch()
                except Exception:
                    branch = "main"
            res = db.init_task(
                args.task,
                branch,
                track=args.track,
                accountable_human=args.owner,
                owner_role=args.role,
                artifact_dir=getattr(args, "artifact_dir", ""),
                item_type=getattr(args, "item_type", ""),
                parent_id=getattr(args, "parent_id", ""),
                title=getattr(args, "title", ""),
                service_id=getattr(args, "service_id", ""),
                external_key=getattr(args, "external_key", ""),
                spec_path=getattr(args, "spec_path", ""),
                status=getattr(args, "status", ""),
            )
        elif args.command == "create-item":
            res = db.create_item(
                item_type=args.item_type,
                title=args.title,
                parent_id=args.parent_id,
                prefix=args.prefix,
                service_id=args.service_id,
                status=args.status,
                track=args.track,
                external_key=args.external_key,
                wave=args.wave,
                spec_path=args.spec_path,
                backlog_item_id=args.backlog_item_id,
                accountable_human=args.owner,
                owner_role=args.role,
                task_id=args.task_id,
            )
        elif args.command == "create-children":
            if args.items_file:
                with open(args.items_file, "r", encoding="utf-8") as f:
                    items_payload = json.load(f)
            elif args.items_json:
                items_payload = json.loads(args.items_json)
            elif args.count > 0:
                items_payload = [{"title": f"Subtask {i + 1}"} for i in range(args.count)]
            else:
                parser.error("create-children requires --items-json, --items-file, or --count > 0")
            res = db.create_children(
                parent_id=args.parent,
                items=items_payload,
                default_status=args.default_status,
                default_prefix=args.prefix,
                default_service_id=args.service_id,
                track=args.track,
                accountable_human=args.owner,
                owner_role=args.role,
            )
        elif args.command == "link-relation":
            res = db.link_relation(args.source, args.target, relation_type=args.relation_type)
        elif args.command == "reparent":
            res = db.reparent_item(args.task, new_parent_id=args.parent)
        elif args.command == "tree":
            root_id = args.task or getattr(args, "pos_task", None)
            if not root_id:
                parser.error("the following arguments are required: --task (or positional TASK_ID)")
            res = db.get_item_tree(root_id)
        elif args.command == "cancel-item":
            res = db.cancel_item(args.task, reason=args.reason)
        elif args.command == "update-phase":
            res = db.update_phase(args.task, args.phase, status=args.status)
        elif args.command == "write-handoff":
            if os.path.exists(args.payload):
                with open(args.payload, 'r', encoding='utf-8') as f:
                    payload_data = json.load(f)
            else:
                payload_data = json.loads(args.payload)
            res = db.write_handoff(args.task, args.from_role, args.to_role, args.action, payload_data)
        elif args.command == "add-defect":
            res = db.add_defect(args.task, args.file, args.line, args.desc)
        elif args.command == "resolve-defect":
            res = db.resolve_defect(args.defect_id)
        elif args.command == "add-vulnerability":
            res = db.add_vulnerability(args.task, args.severity, args.file, args.line, args.desc)
        elif args.command == "mitigate-vulnerability":
            res = db.mitigate_vulnerability(args.id, status=args.status)
        elif args.command == "get-status":
            task_id = args.task or getattr(args, "pos_task", None)
            if not task_id:
                parser.error("the following arguments are required: --task (or positional TASK_ID)")
            res = db.get_task_status(task_id)
        elif args.command == "get-defects":
            res = db.get_defects(args.task, args.status)
        elif args.command == "get-vulnerabilities":
            res = db.get_vulnerabilities(args.task, args.status)
        elif args.command == "get-handoffs":
            res = db.get_handoffs(args.task)
        elif args.command == "set-artifact-dir":
            res = db.set_artifact_dir(args.task, args.dir)
        elif args.command == "get-artifact-dir":
            task_id = args.task or getattr(args, "pos_task", None)
            if not task_id:
                parser.error("the following arguments are required: --task (or positional TASK_ID)")
            res = db.get_artifact_dir(task_id)
        elif args.command == "get-next-task-id":
            res = db.get_next_task_id(
                count=args.count,
                claim=args.claim,
                prefix=args.prefix,
                service_id=args.service,
            )
        elif args.command == "check-id-collisions":
            res = db.check_id_collisions(prefixes=args.prefix)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            if res.get("collisions_count", 0) > 0:
                sys.exit(1)
            return
        elif args.command == "report":
            task_id = args.task or getattr(args, "pos_task", None)
            if not task_id:
                parser.error("the following arguments are required: --task (or positional TASK_ID)")
            res = db.get_feature_report(task_id)
        elif args.command == "export-feature-report":
            res = db.export_feature_html_report(args.task, args.output)
        elif args.command == "stats":
            res = db.get_analytics_stats()
        elif args.command == "export-dashboard":
            res = db.export_html_dashboard(args.output)
        elif args.command == "record-test-run":
            res = db.record_test_run(
                task_id=args.task,
                test_id=args.test_id,
                status=args.status,
                tier=args.tier,
                duration_ms=args.duration_ms,
                commit_sha=args.commit,
            )
        elif args.command == "flaky-tests":
            candidates = db.get_flaky_candidates(task_id=args.task, commit_sha=args.commit)
            res = {"flaky_candidates": candidates, "count": len(candidates)}
        elif args.command == "board-transition":
            payload_obj = json.loads(args.payload_json) if args.payload_json else {}
            res = db.transition_task_board_status(
                task_id=args.task,
                to_status=args.to_status,
                actor_source=args.actor_source,
                expected_version=args.expected_version,
                payload=payload_obj,
            )
        elif args.command == "task-events":
            events = db.get_task_events(
                task_id=args.task,
                after_id=args.after_id,
                actor_source=args.actor_source,
                limit=args.limit,
            )
            res = {"status": "success", "count": len(events), "events": events}
        elif args.command == "event-cursor-get":
            res = {
                "status": "success",
                "consumer_id": args.consumer,
                "last_event_id": db.get_event_cursor(args.consumer),
            }
        elif args.command == "event-cursor-set":
            res = db.advance_event_cursor(args.consumer, args.event_id)
            
        print(json.dumps(res, indent=2, ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"status": "error", "message": str(e)}), file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
