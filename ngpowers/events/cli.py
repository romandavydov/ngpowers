#!/usr/bin/env python3
"""
cli.py - Unified CLI facade for `ngpowers events <subcommand>`.

Subcommands:
- status, validate, inbox, proposals, approve, reject, override, review, pick, link
- doctor, dashboard, ingest, simulate, compile-ci, init (helpers in `setup_ops.py`)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, Optional

from ngpowers.core.config import bootstrap_framework_paths, ensure_within_root, get_events_config, get_project_root
from ngpowers.events.config import validate_events_config
from ngpowers.events.daemon import EventDaemon, check_and_apply_wake_policy
from ngpowers.events.dashboard import create_dashboard_server, export_static_dashboard
from ngpowers.events.dedup import EventDeduplicator
from ngpowers.events.doctor import EventDoctor
from ngpowers.events.setup_ops import (
    compile_ci_workflow,
    detect_events_environment,
    run_events_init_wizard,
    run_simulation,
)
from ngpowers.events.store import EventStore, VALID_GROUP_STATUSES, fmt_dt

bootstrap_framework_paths()

__all__ = [
    "compile_ci_workflow",
    "detect_events_environment",
    "link_fix_to_group",
    "main",
    "pick_group_for_ide",
    "run_events_init_wizard",
    "run_simulation",
]


def pick_group_for_ide(project_root: str, target_id: str, db_path: Optional[str] = None) -> Dict[str, Any]:
    """Returns a compact, ready-to-solve context bundle for an IDE agent picking a backlog item."""
    store = EventStore(project_root=project_root, db_path=db_path)
    grp = store.get_error_group(target_id)
    inbox_row = None
    if not grp:
        row = store.db.run_query(
            "SELECT inbox_id, group_id, brief_path, worktree_path, status FROM event_inbox WHERE inbox_id = ?;",
            (target_id,),
            fetch_all=False,
        )
        if row:
            inbox_row = {"inbox_id": row[0], "group_id": row[1], "brief_path": row[2], "worktree_path": row[3], "status": row[4]}
            grp = store.get_error_group(row[1])
    else:
        row = store.db.run_query(
            "SELECT inbox_id, group_id, brief_path, worktree_path, status FROM event_inbox WHERE group_id = ? ORDER BY started_at DESC LIMIT 1;",
            (grp["group_id"],),
            fetch_all=False,
        )
        if row:
            inbox_row = {"inbox_id": row[0], "group_id": row[1], "brief_path": row[2], "worktree_path": row[3], "status": row[4]}

    if not grp:
        return {"found": False, "error": f"No error group or inbox item found for '{target_id}'."}

    brief_text = ""
    if inbox_row and inbox_row.get("brief_path") and os.path.isfile(inbox_row["brief_path"]):
        try:
            with open(inbox_row["brief_path"], "r", encoding="utf-8", errors="replace") as f:
                brief_text = f.read(6000)
        except OSError:
            pass

    return {
        "found": True,
        "group": grp,
        "inbox": inbox_row,
        "brief_markdown": brief_text,
        "recent_feedback": store.get_recent_proposal_feedback(service_id=grp["service_id"], limit=5),
    }


def link_fix_to_group(
    project_root: str,
    target_id: str,
    *,
    commit_sha: str = "",
    task_id: str = "",
    status: str = "FIX_MERGED_PENDING_DEPLOY",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Links a fix commit SHA and/or task ID back to an error group for Release-Aware deduplication."""
    sha = str(commit_sha or "").strip()
    tid = str(task_id or "").strip()
    st = str(status or "FIX_MERGED_PENDING_DEPLOY").strip()

    if not sha and not tid:
        return {"found": False, "status": "error", "error": "Provide --commit and/or --task to link a fix."}
    if sha and not re.fullmatch(r"[A-Za-z0-9._-]{4,64}", sha):
        return {"found": False, "status": "error", "error": f"Invalid commit SHA/ref format: '{sha}'."}
    if tid and not re.fullmatch(r"[A-Za-z0-9._:/#-]{2,64}", tid):
        return {"found": False, "status": "error", "error": f"Invalid task ID format: '{tid}'."}
    if st not in VALID_GROUP_STATUSES:
        return {"found": False, "status": "error", "error": f"Invalid group status '{st}'."}

    store = EventStore(project_root=project_root, db_path=db_path)
    grp = store.get_error_group(target_id)
    if not grp:
        row = store.db.run_query(
            "SELECT group_id FROM event_inbox WHERE inbox_id = ?;",
            (target_id,),
            fetch_all=False,
        )
        if row:
            grp = store.get_error_group(row[0])
    if not grp:
        return {"found": False, "status": "error", "error": f"No error group or inbox item found for '{target_id}'."}

    fix_merged_at = fmt_dt() if st == "FIX_MERGED_PENDING_DEPLOY" else None
    updated = store.update_group_status(
        grp["group_id"],
        st,
        linked_task_id=tid or None,
        fix_commit_sha=sha or None,
        fix_merged_at=fix_merged_at,
    )
    return {"found": True, "status": "linked", "group_id": updated["group_id"], "group": updated}


def _interactive_review(
    store: EventStore,
    *,
    input_fn=None,
    is_tty: Optional[bool] = None,
) -> Dict[str, Any]:
    tty = sys.stdin.isatty() if is_tty is None else bool(is_tty)
    if not tty and input_fn is None:
        return {
            "status": "non_interactive_tty_required",
            "reviewed": 0,
            "error": (
                "Interactive review requires a TTY. "
                "Use 'ngpowers events proposals --status PENDING --json' and "
                "'approve'/'reject'/'override' instead."
            ),
        }
    props = store.list_proposals(status="PENDING", limit=50)
    if not props:
        print("[Events Review] No pending proposals to review.")
        return {"reviewed": 0}
    reader = input_fn or input
    reviewed = 0
    for p in props:
        print("\n" + "=" * 68)
        print(f"Proposal {p['proposal_id']} | {p['target_type']}:{p['target_id']} | confidence={int(p['confidence']*100)}%")
        print(f"Recommendation: {p['recommended_action']} -> {p['recommended_value']}")
        print(f"Rationale     : {p['rationale']}")
        for ev in (p.get("evidence") or [])[:5]:
            print(f"  * {ev}")
        try:
            choice = reader("Decision ([a]pprove / [o]verride / [r]eject / [s]kip / [q]uit): ").strip().lower()
            if choice == "q":
                break
            if choice == "s" or not choice:
                continue
            if choice == "a":
                store.decide_proposal(p["proposal_id"], "APPROVED", decided_by="cli-human")
                reviewed += 1
            elif choice == "o":
                ov = reader("New status/value: ").strip()
                rs = reader("Reason: ").strip()
                store.decide_proposal(p["proposal_id"], "OVERRIDDEN", decided_by="cli-human", override_value=ov, reason=rs)
                reviewed += 1
            elif choice == "r":
                rs = reader("Reject reason: ").strip()
                store.decide_proposal(p["proposal_id"], "REJECTED", decided_by="cli-human", reason=rs)
                reviewed += 1
        except (EOFError, KeyboardInterrupt):
            break
        except ValueError as exc:
            print(f"[Events Review] Error: {exc}", file=sys.stderr)
    return {"reviewed": reviewed}


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Events CLI (Backlog, Proposals, Doctor, Dashboard, Simulate)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--dir", dest="project_root", default=None)
        p.add_argument("--json", action="store_true")

    _add_common(sub.add_parser("status"))
    _add_common(sub.add_parser("validate"))

    p_inb = sub.add_parser("inbox")
    _add_common(p_inb)
    p_inb.add_argument("--status", default="")
    p_inb.add_argument("--service", default="")
    p_inb.add_argument("--limit", type=int, default=30)

    p_prop = sub.add_parser("proposals")
    _add_common(p_prop)
    p_prop.add_argument("--status", default="PENDING")
    p_prop.add_argument("--limit", type=int, default=30)

    p_app = sub.add_parser("approve")
    _add_common(p_app)
    p_app.add_argument("proposal_id")
    p_app.add_argument("--reason", default="")

    p_rej = sub.add_parser("reject")
    _add_common(p_rej)
    p_rej.add_argument("proposal_id")
    p_rej.add_argument("--reason", default="")

    p_ov = sub.add_parser("override")
    _add_common(p_ov)
    p_ov.add_argument("proposal_id")
    p_ov.add_argument("--value", required=True)
    p_ov.add_argument(
        "--rule-status",
        default="",
        help="Optional companion dedup_rule status override (ACTIVE|SHADOW|SUSPECT|ROLLED_BACK|REJECTED)",
    )
    p_ov.add_argument("--reason", default="")

    _add_common(sub.add_parser("review"))

    p_pick = sub.add_parser("pick")
    _add_common(p_pick)
    p_pick.add_argument("target_id")

    p_link = sub.add_parser("link")
    _add_common(p_link)
    p_link.add_argument("target_id", help="Error group ID (GRP-*) or inbox ID (INB-*)")
    p_link.add_argument("--commit", dest="commit_sha", default="", help="Fix commit SHA or ref")
    p_link.add_argument("--task", dest="task_id", default="", help="Linked PDLC task ID or PR ref")
    p_link.add_argument("--status", default="FIX_MERGED_PENDING_DEPLOY", help="Target group status")

    p_doc = sub.add_parser("doctor")
    _add_common(p_doc)
    p_doc.add_argument("--skip-release-audit", action="store_true")
    p_doc.add_argument(
        "--dry-run",
        "--read-only",
        dest="read_only",
        action="store_true",
        help="Inspect health without mutating state.db or creating proposals",
    )

    p_dash = sub.add_parser("dashboard")
    _add_common(p_dash)
    p_dash.add_argument("--port", type=int, default=0)
    p_dash.add_argument("--static", action="store_true")
    p_dash.add_argument("--output", default=None)
    p_dash.add_argument("--no-browser", action="store_true")

    p_ing = sub.add_parser("ingest")
    _add_common(p_ing)
    p_ing.add_argument("--service", default="default")
    p_ing.add_argument("--source", default="cli")
    p_ing.add_argument("--severity", default="error")
    p_ing.add_argument("--message", required=True)
    p_ing.add_argument("--stacktrace", default="")
    p_ing.add_argument("--release-sha", default="")

    p_sim = sub.add_parser("simulate")
    _add_common(p_sim)
    p_sim.add_argument("--burst", type=int, default=1000)
    p_sim.add_argument("--static-dashboard", default=None)

    p_ci = sub.add_parser("compile-ci")
    _add_common(p_ci)
    p_ci.add_argument("--provider", choices=["github", "gitlab"], default="github")
    p_ci.add_argument("--output", default=None)

    p_init = sub.add_parser("init")
    _add_common(p_init)
    p_init.add_argument("--non-interactive", action="store_true")
    p_init.add_argument("--mode", default="daemon")
    p_init.add_argument("--wake-policy", default="auto_respawn_on_ide")

    args = parser.parse_args()
    root = os.path.abspath(args.project_root or get_project_root())

    def _emit(obj: Any) -> None:
        print(json.dumps(obj, indent=2, ensure_ascii=False))

    if args.cmd == "status":
        d = EventDaemon(project_root=root)
        st = d.get_status()
        st["wake_check"] = check_and_apply_wake_policy(root, trigger="cli", read_only=True)
        _emit(st)
        return

    if args.cmd == "validate":
        rep = validate_events_config(get_events_config(root), project_root=root)
        _emit(rep)
        sys.exit(0 if rep["valid"] else 1)

    if args.cmd == "inbox":
        store = EventStore(project_root=root)
        statuses = [s.strip() for s in args.status.split(",") if s.strip()] if args.status else None
        items = store.list_priority_backlog(statuses=statuses, service_id=args.service, limit=args.limit)
        if args.json:
            print(json.dumps({"count": len(items), "items": items}, indent=2, ensure_ascii=False))
        else:
            if not items:
                print("[Events Inbox] Empty.")
            for g in items:
                print(f"{g['group_id']} | {g['status']:<26} | P={g['priority_score']:<6} | x{g['occurrence_count']:<6} | {g['service_id']} | {g['title'][:70]}")
        return

    if args.cmd == "proposals":
        store = EventStore(project_root=root)
        items = store.list_proposals(status=args.status, limit=args.limit)
        _emit({"count": len(items), "precision": store.get_proposal_precision_stats(), "proposals": items})
        return

    if args.cmd in ("approve", "reject", "override"):
        store = EventStore(project_root=root)
        try:
            if args.cmd == "approve":
                res = store.decide_proposal(args.proposal_id, "APPROVED", decided_by="cli-human", reason=args.reason)
            elif args.cmd == "reject":
                res = store.decide_proposal(args.proposal_id, "REJECTED", decided_by="cli-human", reason=args.reason)
            else:
                res = store.decide_proposal(
                    args.proposal_id,
                    "OVERRIDDEN",
                    decided_by="cli-human",
                    override_value=args.value,
                    reason=args.reason,
                    rule_override=args.rule_status,
                )
            _emit(res)
        except ValueError as exc:
            _emit({"status": "error", "error": str(exc)})
            sys.exit(1)
        return

    if args.cmd == "review":
        store = EventStore(project_root=root)
        res = _interactive_review(store)
        _emit(res)
        if res.get("status") == "non_interactive_tty_required":
            sys.exit(2)
        return

    if args.cmd == "pick":
        res = pick_group_for_ide(root, args.target_id)
        _emit(res)
        if not res.get("found"):
            sys.exit(1)
        return

    if args.cmd == "link":
        res = link_fix_to_group(
            root,
            args.target_id,
            commit_sha=args.commit_sha,
            task_id=args.task_id,
            status=args.status,
        )
        _emit(res)
        if not res.get("found") or res.get("status") == "error":
            sys.exit(1)
        return

    if args.cmd == "doctor":
        doc = EventDoctor(project_root=root)
        _emit(doc.run_all(include_release_visibility=not args.skip_release_audit, read_only=args.read_only))
        return

    if args.cmd == "dashboard":
        if args.static:
            _emit(export_static_dashboard(root, output_path=args.output))
            return
        cfg = get_events_config(root)
        d_cfg = cfg.get("daemon") or {}
        port = args.port or int(d_cfg.get("dashboard_port", 8788))
        host = str(d_cfg.get("dashboard_host", "127.0.0.1"))
        srv, url, _tok = create_dashboard_server(root, host=host, port=port)
        print(f"[Events Dashboard] {url}")
        if not args.no_browser:
            import webbrowser
            try:
                webbrowser.open(url)
            except Exception:
                pass
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return

    if args.cmd == "ingest":
        dedup = EventDeduplicator(project_root=root)
        res = dedup.ingest_batch([{
            "source_id": args.source,
            "service_id": args.service,
            "severity": args.severity,
            "message": args.message,
            "stacktrace": args.stacktrace,
            "release_sha": args.release_sha,
        }])
        _emit(res)
        return

    if args.cmd == "simulate":
        _emit(run_simulation(root, burst_count=args.burst, isolated=True, static_dashboard_path=args.static_dashboard))
        return

    if args.cmd == "compile-ci":
        yml = compile_ci_workflow(args.provider)
        if args.output:
            safe_out = ensure_within_root(root, args.output, "ci_workflow_output")
            os.makedirs(os.path.dirname(safe_out), exist_ok=True)
            with open(safe_out, "w", encoding="utf-8") as f:
                f.write(yml)
            _emit({"status": "written", "path": safe_out, "provider": args.provider})
        else:
            print(yml)
        return

    if args.cmd == "init":
        res = run_events_init_wizard(
            root,
            interactive=(not args.non_interactive and sys.stdin.isatty()),
            mode=args.mode,
            wake_policy=args.wake_policy,
        )
        _emit(res)
        if res.get("status") != "initialized":
            sys.exit(1)


if __name__ == "__main__":
    main()
