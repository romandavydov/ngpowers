#!/usr/bin/env python3
import os
import sys
import sqlite3
import json
import argparse

def resolve_db_path(db_arg=None):
    if db_arg:
        return os.path.abspath(db_arg)
    
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir_name = os.path.basename(os.path.abspath(os.path.join(script_dir, ".."))) # '.ngpowers' or '.agents'
    if parent_dir_name.lower() in ("ngpowers", ".ngpowers"):
        parent_dir_name = ".ngpowers"
    elif parent_dir_name.lower() in ("agents", ".agents"):
        parent_dir_name = ".agents"
    
    # Walk up from current working directory to find the Git repository root
    curr = os.getcwd()
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".git")):
            return os.path.join(curr, parent_dir_name, "state.db")
        curr = os.path.dirname(curr)
        
    # Fallback to current working directory
    return os.path.join(os.getcwd(), parent_dir_name, "state.db")

class StateDB:
    def __init__(self, db_path):
        self.db_path = db_path
        self.conn = None
        self.init_db()

    def connect(self):
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute("PRAGMA foreign_keys = ON;")

    def close(self):
        if self.conn:
            self.conn.close()

    def init_db(self):
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
            
        self.connect()
        cursor = self.conn.cursor()
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            branch_name TEXT,
            current_phase INTEGER DEFAULT 0,
            status TEXT DEFAULT 'active',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS handoffs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            sender TEXT,
            recipient TEXT,
            action TEXT,
            payload TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS defects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT,
            file_path TEXT,
            line_number INTEGER,
            description TEXT,
            status TEXT DEFAULT 'open',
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
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
        );""")

        cursor.execute("""
        CREATE TABLE IF NOT EXISTS task_artifacts (
            task_id TEXT PRIMARY KEY,
            artifact_dir TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );""")

        self.conn.commit()
        self.close()

    def run_query(self, query, params=(), commit=False, fetch_all=True):
        self.connect()
        cursor = self.conn.cursor()
        cursor.execute(query, params)
        res = None
        if commit:
            self.conn.commit()
        else:
            res = cursor.fetchall() if fetch_all else cursor.fetchone()
        self.close()
        return res

    def init_task(self, task_id, branch_name):
        query = """
        INSERT INTO tasks (task_id, branch_name, updated_at)
        VALUES (?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(task_id) DO UPDATE SET
            branch_name = excluded.branch_name,
            updated_at = CURRENT_TIMESTAMP;
        """
        self.run_query(query, (task_id, branch_name), commit=True)
        return {"status": "success", "message": f"Task {task_id} initialized in DB: {self.db_path}"}

    def update_phase(self, task_id, phase):
        query = "UPDATE tasks SET current_phase = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;"
        self.run_query(query, (phase, task_id), commit=True)
        return {"status": "success", "message": f"Task {task_id} moved to phase {phase}."}

    def write_handoff(self, task_id, sender, recipient, action, payload_data):
        payload_str = json.dumps(payload_data)
        query = """
        INSERT INTO handoffs (task_id, sender, recipient, action, payload)
        VALUES (?, ?, ?, ?, ?);
        """
        self.run_query(query, (task_id, sender, recipient, action, payload_str), commit=True)
        return {"status": "success", "message": "Handoff transaction logged."}

    def add_defect(self, task_id, file_path, line_number, description):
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
        query = """
        INSERT INTO vulnerabilities (task_id, severity, file_path, line_number, description)
        VALUES (?, ?, ?, ?, ?);
        """
        self.run_query(query, (task_id, severity, file_path, line_number, description), commit=True)
        return {"status": "success", "message": "Vulnerability logged."}

    def get_task_status(self, task_id):
        task_data = self.run_query("SELECT task_id, branch_name, current_phase, status FROM tasks WHERE task_id = ?;", (task_id,), fetch_all=False)
        if not task_data:
            return {"status": "error", "message": f"Task {task_id} not found."}
            
        defects_count = self.run_query("SELECT COUNT(*) FROM defects WHERE task_id = ? AND status = 'open';", (task_id,), fetch_all=False)[0]
        vulns_count = self.run_query("SELECT COUNT(*) FROM vulnerabilities WHERE task_id = ? AND status = 'open';", (task_id,), fetch_all=False)[0]
        
        return {
            "task_id": task_data[0],
            "branch_name": task_data[1],
            "current_phase": task_data[2],
            "status": task_data[3],
            "open_defects": defects_count,
            "open_vulnerabilities": vulns_count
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
            "payload": json.loads(r[4]),
            "timestamp": r[5]
        } for r in rows]

    def set_artifact_dir(self, task_id, artifact_dir):
        """Save artifact directory for a task."""
        self.run_query(
            "INSERT INTO task_artifacts (task_id, artifact_dir) VALUES (?, ?) " 
            "ON CONFLICT(task_id) DO UPDATE SET artifact_dir = excluded.artifact_dir;",
            (task_id, artifact_dir),
            commit=True
        )
        return {"status": "success", "message": f"Artifact dir for {task_id}: {artifact_dir}"}

    def get_artifact_dir(self, task_id):
        """Get artifact directory for a task."""
        row = self.run_query(
            "SELECT artifact_dir FROM task_artifacts WHERE task_id = ?;",
            (task_id,),
            fetch_all=False
        )
        if row:
            return {"status": "success", "artifact_dir": row[0]}
        return {"status": "error", "message": f"No artifact dir for {task_id}"}



def main():
    parser = argparse.ArgumentParser(description="Local State Manager")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    p_init = subparsers.add_parser("init-task")
    p_init.add_argument("--task", required=True)
    p_init.add_argument("--branch", default="master")
    
    p_phase = subparsers.add_parser("update-phase")
    p_phase.add_argument("--task", required=True)
    p_phase.add_argument("--phase", type=int, required=True)
    
    p_hand = subparsers.add_parser("write-handoff")
    p_hand.add_argument("--task", required=True)
    p_hand.add_argument("--from-role", required=True)
    p_hand.add_argument("--to-role", required=True)
    p_hand.add_argument("--action", required=True)
    p_hand.add_argument("--payload", required=True)

    p_def = subparsers.add_parser("add-defect")
    p_def.add_argument("--task", required=True)
    p_def.add_argument("--file", required=True)
    p_def.add_argument("--line", type=int, required=True)
    p_def.add_argument("--desc", required=True)
    
    p_redef = subparsers.add_parser("resolve-defect")
    p_redef.add_argument("--defect-id", type=int, required=True)

    p_vuln = subparsers.add_parser("add-vulnerability")
    p_vuln.add_argument("--task", required=True)
    p_vuln.add_argument("--severity", choices=["high", "medium", "low"], default="medium")
    p_vuln.add_argument("--file", required=True)
    p_vuln.add_argument("--line", type=int, required=True)
    p_vuln.add_argument("--desc", required=True)
    
    p_stat = subparsers.add_parser("get-status")
    p_stat.add_argument("--task", required=True)
    
    p_getdef = subparsers.add_parser("get-defects")
    p_getdef.add_argument("--task", required=True)
    p_getdef.add_argument("--status", choices=["open", "resolved"])

    p_getvuln = subparsers.add_parser("get-vulnerabilities")
    p_getvuln.add_argument("--task", required=True)
    p_getvuln.add_argument("--status", choices=["open", "mitigated"])

    p_gethand = subparsers.add_parser("get-handoffs")
    p_gethand.add_argument("--task", required=True)

    p_artdir = subparsers.add_parser("set-artifact-dir")
    p_artdir.add_argument("--task", required=True)
    p_artdir.add_argument("--dir", required=True)

    p_getartdir = subparsers.add_parser("get-artifact-dir")
    p_getartdir.add_argument("--task", required=True)
    
    args = parser.parse_args()
    resolved_db = resolve_db_path(args.db)
    db = StateDB(resolved_db)
    
    try:
        if args.command == "init-task":
            res = db.init_task(args.task, args.branch)
        elif args.command == "update-phase":
            res = db.update_phase(args.task, args.phase)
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
        elif args.command == "get-status":
            res = db.get_task_status(args.task)
        elif args.command == "get-defects":
            res = db.get_defects(args.task, args.status)
        elif args.command == "get-vulnerabilities":
            res = db.get_vulnerabilities(args.task, args.status)
        elif args.command == "get-handoffs":
            res = db.get_handoffs(args.task)
        elif args.command == "set-artifact-dir":
            res = db.set_artifact_dir(args.task, args.dir)
        elif args.command == "get-artifact-dir":
            res = db.get_artifact_dir(args.task)
            
        print(json.dumps(res, indent=2, ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"status": "error", "message": str(e)}), file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
