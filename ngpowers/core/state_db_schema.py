#!/usr/bin/env python3
"""SQLite schema definition and idempotent PRAGMA user_version migrations for NGPowers state.db."""

import sqlite3

SCHEMA_VERSION = 4


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Ensure state.db schema is at SCHEMA_VERSION using PRAGMA user_version fast-path."""
    cursor = conn.cursor()
    try:
        ver_row = cursor.execute("PRAGMA user_version;").fetchone()
        current_ver = int(ver_row[0]) if ver_row and ver_row[0] is not None else 0
        if current_ver == SCHEMA_VERSION:
            sentinel = cursor.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='board_commands' LIMIT 1;"
            ).fetchone()
            if sentinel:
                return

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
            description TEXT DEFAULT '',
            constraints_text TEXT DEFAULT '',
            acceptance_criteria TEXT DEFAULT '',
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
            ("description", "TEXT DEFAULT ''"),
            ("constraints_text", "TEXT DEFAULT ''"),
            ("acceptance_criteria", "TEXT DEFAULT ''"),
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
            correlation_id TEXT DEFAULT '',
            idempotency_key TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );""")
        existing_te_cols = {row[1] for row in cursor.execute("PRAGMA table_info(task_events);").fetchall()}
        for col_name, col_def in (
            ("correlation_id", "TEXT DEFAULT ''"),
            ("idempotency_key", "TEXT DEFAULT ''"),
        ):
            if col_name not in existing_te_cols:
                cursor.execute(f"ALTER TABLE task_events ADD COLUMN {col_name} {col_def};")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_task_events_created ON task_events(created_at);")
        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_task_events_idempotency "
            "ON task_events(idempotency_key) WHERE COALESCE(idempotency_key, '') != '';"
        )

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

        dep_cols = {row[1] for row in cursor.execute("PRAGMA table_info(deployments);").fetchall()}
        for col_name, col_def in (
            ("commit_sha", "TEXT DEFAULT ''"),
            ("release_version", "TEXT DEFAULT ''"),
            ("rolled_back_at", "DATETIME"),
            ("rollback_reason", "TEXT DEFAULT ''"),
            ("release_id", "TEXT DEFAULT ''"),
            ("artifact_digest", "TEXT DEFAULT ''"),
            ("provider", "TEXT DEFAULT ''"),
            ("run_id", "TEXT DEFAULT ''"),
            ("approval_id", "TEXT DEFAULT ''"),
            ("duration_sec", "INTEGER DEFAULT 0"),
            ("pipeline_url", "TEXT DEFAULT ''"),
            ("job_url", "TEXT DEFAULT ''"),
            ("trigger_type", "TEXT DEFAULT 'deploy'"),
            ("idempotency_key", "TEXT DEFAULT ''"),
        ):
            if col_name not in dep_cols:
                cursor.execute(f"ALTER TABLE deployments ADD COLUMN {col_name} {col_def};")
        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_deployments_idempotency "
            "ON deployments(idempotency_key) WHERE idempotency_key != '';"
        )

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

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS human_prompts (
            prompt_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            run_id TEXT DEFAULT '',
            node_id TEXT DEFAULT '',
            task_version INTEGER DEFAULT 1,
            prompt_kind TEXT NOT NULL DEFAULT 'gate_approval',
            payload_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'PENDING',
            answer_json TEXT DEFAULT '{}',
            answered_via TEXT DEFAULT '',
            answered_by TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            answered_at TEXT DEFAULT '',
            expires_at TEXT DEFAULT ''
        );""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_human_prompts_task_status ON human_prompts(task_id, status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_human_prompts_status ON human_prompts(status, expires_at);")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS board_commands (
            cmd_id TEXT PRIMARY KEY,
            task_id TEXT DEFAULT '',
            command_type TEXT NOT NULL,
            driver TEXT NOT NULL DEFAULT 'auto',
            args_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'PENDING',
            pid INTEGER,
            log_path TEXT DEFAULT '',
            error_text TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_board_commands_status ON board_commands(status, created_at);")

        cursor.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")
        conn.commit()
    finally:
        cursor.close()
