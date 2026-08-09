#!/usr/bin/env python3
import os
import sys

# Dynamic project root & root scripts path resolution
_script_dir = os.path.dirname(os.path.abspath(__file__))
_curr = _script_dir
_project_root = None
while _curr != os.path.dirname(_curr):
    if os.path.exists(os.path.join(_curr, '.git')):
        _project_root = _curr
        break
    _curr = os.path.dirname(_curr)
if not _project_root:
    _project_root = os.path.abspath(os.path.join(_script_dir, '..', '..', '..'))

_root_scripts = os.path.join(_project_root, 'scripts')
if os.path.exists(_root_scripts) and _root_scripts not in sys.path:
    sys.path.insert(0, _root_scripts)
import sys
import os
import re
import json

DANGEROUS_PATTERNS = [
    (r"DROP\s+COLUMN", "CRITICAL", "Удаление колонки нарушает Zero-Downtime Deployment. Используйте паттерн Expand-and-Contract."),
    (r"DROP\s+TABLE", "CRITICAL", "Удаление таблицы приведет к ошибкам в работающем коде."),
    (r"RENAME\s+COLUMN", "HIGH", "Переименование колонки ломает текущую версию приложения. Добавьте новую колонку вместо переименования."),
    (r"RENAME\s+TO", "HIGH", "Переименование таблицы ломает запросы текущей версии приложения."),
    (r"ALTER\s+COLUMN\s+.*\s+SET\s+NOT\s+NULL", "MEDIUM", "Добавление NOT NULL без DEFAULT может вызвать сбой при вставках со старого кода.")
]

def analyze_migration_file(filepath):
    issues = []
    if not os.path.exists(filepath):
        return issues

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    lines = content.splitlines()
    for line_idx, line in enumerate(lines, 1):
        # Ignore comments
        clean_line = re.sub(r"--.*$", "", line).strip()
        if not clean_line:
            continue

        for pattern, severity, recommendation in DANGEROUS_PATTERNS:
            if re.search(pattern, clean_line, re.IGNORECASE):
                issues.append({
                    "file": filepath,
                    "line": line_idx,
                    "severity": severity,
                    "statement": clean_line,
                    "recommendation": recommendation
                })
    return issues

def triage_db(target_dir="."):
    migration_files = []
    for root, _, files in os.walk(target_dir):
        for file in files:
            if file.endswith(".sql") and ("migration" in root.lower() or "migrations" in root.lower() or file.startswith("V") or file.endswith(".up.sql")):
                migration_files.append(os.path.join(root, file))

    if not migration_files:
        print(json.dumps({"status": "success", "message": "Файлы миграций SQL не обнаружены или проверены."}))
        sys.exit(0)

    all_issues = []
    for mig_file in migration_files:
        all_issues.extend(analyze_migration_file(mig_file))

    if not all_issues:
        print(json.dumps({"status": "success", "message": f"Проверено файлов миграций: {len(migration_files)}. Опасных DDL-операций не обнаружено."}))
        sys.exit(0)

    print(json.dumps({
        "status": "unsafe_migrations",
        "total_files_checked": len(migration_files),
        "total_issues": len(all_issues),
        "issues": all_issues
    }, indent=2, ensure_ascii=False))
    sys.exit(1)

if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "."
    triage_db(target)
