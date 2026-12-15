#!/usr/bin/env python3
"""
activate_subtask.py - Optional On-Demand Subtask Activator for NGPowers Epics.

Bridges the 2-Tier Epic Decomposition (`docs/epics/<epic>/tasks/<task_id>_<slug>.md`)
with the active SDLC execution pipeline (`docs/active/<task_id>_<slug>/{purpose,prd,task}.md`)
and SQLite `state.db` / `TaskLifecycleFSM` ONLY when explicitly requested by the user.
"""

import argparse
import json
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
from load_config import (
    bootstrap_framework_paths,
    extract_task_frontmatter,
    find_epic_subtask_spec_by_task_id,
    get_docs_path,
    get_project_root,
)

from state_db import StateDB, resolve_db_path
from task_lifecycle import TaskLifecycleFSM


class SubtaskSpecParser:
    """Parses a self-contained subtask specification markdown file into structured sections."""

    TASK_ID_PATTERN = re.compile(r"([A-Z]+-\d+)", re.IGNORECASE)

    @classmethod
    def parse_file(cls, spec_path: str) -> Dict[str, str]:
        with open(spec_path, "r", encoding="utf-8") as f:
            content = f.read()

        filename = os.path.basename(spec_path)
        stem = os.path.splitext(filename)[0]

        task_id_match = cls.TASK_ID_PATTERN.search(stem) or cls.TASK_ID_PATTERN.search(content[:300])
        task_id = task_id_match.group(1).upper() if task_id_match else stem.upper()

        title_match = re.search(r"^#\s+.*?(?:—|-|:)\s*(.+)$", content, re.MULTILINE)
        title = title_match.group(1).strip() if title_match else stem

        checklist_lines = cls._extract_checklist_lines(content)
        rollback_line = cls._extract_rollback(content)

        fm = extract_task_frontmatter(spec_path)
        parent_id = str(fm.get("parent_id") or fm.get("epic_id") or "").strip().upper()
        item_type = str(fm.get("item_type") or "task").strip().lower()
        external_key = str(fm.get("external_key") or "").strip()

        if not parent_id:
            m_parent = re.search(r"(?:parent_id|epic_id|родитель|эпик)\s*[:=]\s*`?([A-Z][A-Z0-9]*-\d+)`?", content[:800], re.IGNORECASE)
            if m_parent:
                parent_id = m_parent.group(1).upper()
            else:
                epic_folder = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(spec_path))))
                m_ep = cls.TASK_ID_PATTERN.match(epic_folder)
                if m_ep and not epic_folder.upper().startswith("EPIC-"):
                    parent_id = m_ep.group(1).upper()

        return {
            "task_id": task_id,
            "folder_name": stem,
            "title": title,
            "parent_id": parent_id,
            "item_type": item_type or "task",
            "external_key": external_key,
            "checklist": "\n".join(checklist_lines),
            "rollback": rollback_line or "Откат коммитов ветки подзадачи (git revert) и удаление изолированного Git Worktree.",
        }

    @staticmethod
    def _extract_checklist_lines(content: str) -> List[str]:
        items = []
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("- [ ]") or stripped.startswith("- `[ ]`"):
                if "ЗАПРЕЩЕНО" not in stripped:
                    items.append(f"    {stripped}")
        if not items:
            items = [
                "    - `[ ]` Реализовать изменения согласно `source_spec` и `Delta Specs`",
                "    - `[ ]` Покрыть изменения unit-тестами по сценариям приёмки",
            ]
        return items

    @staticmethod
    def _extract_rollback(content: str) -> str:
        for line in content.splitlines():
            if "отката" in line.lower() or "rollback" in line.lower():
                parts = line.split(":", 1)
                if len(parts) == 2 and parts[1].strip():
                    return parts[1].strip()
        return ""


class SubtaskArtifactBuilder:
    """Builds a slim, zero-duplication Phase 2 task.md manifest referencing the epic subtask spec."""

    @classmethod
    def build_task_md(
        cls,
        parsed: Dict[str, str],
        epic_spec_rel: str,
        epic_spec_link: Optional[str] = None,
    ) -> str:
        task_id = parsed["task_id"]
        title = parsed["title"]
        spec_name = os.path.basename(epic_spec_rel)
        link_target = epic_spec_link or epic_spec_rel
        return f"""---
task_id: {task_id}
track: epic_slice
source_spec: {epic_spec_rel}
---
# Чек-лист задач: {task_id} — {title}

## Подготовка к реализации
* **Спецификация подзадачи (SSOT):** [{spec_name}]({link_target})
* **Затронутые сервисы/папки:** Согласно секции `Delta Specs` в `source_spec` (`{epic_spec_rel}`).
* **Зависимости:** Утверждённые контракты родительского эпика.
* **Стратегия отката:** {parsed['rollback']}

---

## Фазовые гейты SDLC

- `[x]` Фаза 0: Бизнес-цели и концепт (делегировано в `source_spec`)
- `[x]` Фаза 1: Архитектура, контракты и Delta Specs (делегировано в `source_spec`)
- `[x]` Фаза 2: План реализации сформирован (`task.md`)
- `[ ]` Фаза 3: Локальная разработка кода
{parsed['checklist']}
- `[ ]` Фаза 4: Верификация и тестирование
    - `[ ]` Проверить сборку, компиляцию и пройти линтинг
    - `[ ]` Написать и запустить модульные/интеграционные тесты по сценариям приёмки
    - `[ ]` Провести сканирование безопасности и сформировать отчёт `walkthrough.md`
"""


def activate_subtask_spec(
    spec_path: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    overwrite: bool = False,
) -> Dict[str, object]:
    """
    Activates a single subtask specification from `docs/epics/<epic>/tasks/<task>.md`
    into a slim `docs/active/<task_folder>/task.md` (`track=epic_slice`) and registers it in `state.db`.
    """
    if not project_root:
        project_root = get_project_root()
    project_root = os.path.abspath(project_root)

    abs_spec = spec_path if os.path.isabs(spec_path) else os.path.join(project_root, spec_path)
    if not os.path.isfile(abs_spec):
        return {"status": "error", "message": f"Subtask specification not found: {abs_spec}"}

    parsed = SubtaskSpecParser.parse_file(abs_spec)
    task_id = parsed["task_id"]
    folder_name = parsed["folder_name"]

    active_base = get_docs_path("active", project_root)
    target_dir = os.path.join(active_base, folder_name)
    os.makedirs(target_dir, exist_ok=True)

    rel_spec = os.path.relpath(abs_spec, project_root).replace("\\", "/")
    task_spec_link = os.path.relpath(abs_spec, target_dir).replace("\\", "/")
    task_path = os.path.join(target_dir, "task.md")

    created_files = []
    if overwrite or not os.path.exists(task_path):
        with open(task_path, "w", encoding="utf-8") as f:
            f.write(SubtaskArtifactBuilder.build_task_md(parsed, rel_spec, epic_spec_link=task_spec_link))
        created_files.append(os.path.relpath(task_path, project_root).replace("\\", "/"))

    # Register in state.db & TaskLifecycleFSM at Phase 2 (SPEC_APPROVED, epic_slice track)
    resolved_db = resolve_db_path(db_path, project_root=project_root)
    db = StateDB(resolved_db)

    existing_row = db.get_task_status(task_id)
    if existing_row and existing_row.get("status") != "error":
        ex_parent = str(existing_row.get("parent_id") or "").strip().upper()
        req_parent = str(parsed.get("parent_id") or "").strip().upper()
        if ex_parent and req_parent and ex_parent != req_parent:
            return {
                "status": "error",
                "message": (
                    f"Task ID collision: '{task_id}' already belongs to parent '{ex_parent}' in state.db, "
                    f"cannot activate under '{req_parent}'."
                ),
            }

    rel_artifact_dir = os.path.relpath(target_dir, project_root).replace("\\", "/")

    db.init_task(
        task_id,
        f"feat/{folder_name}",
        track="epic_slice",
        sdd_spec_id=rel_spec,
        artifact_dir=rel_artifact_dir,
        item_type=parsed.get("item_type") or "task",
        parent_id=parsed.get("parent_id") or "",
        title=parsed["title"],
        external_key=parsed.get("external_key") or "",
        spec_path=rel_spec,
        status="active",
    )
    db.update_phase(task_id, 2)

    try:
        fsm = TaskLifecycleFSM(project_root=project_root)
        fsm.init_task(task_id, title=parsed["title"], preserve_existing=True)
        fsm.transition(task_id, "SPEC_APPROVED", actor="activate_subtask", note=f"Activated epic_slice from {rel_spec}", force=True)
    except Exception:
        pass

    return {
        "status": "success",
        "task_id": task_id,
        "title": parsed["title"],
        "track": "epic_slice",
        "source_spec": rel_spec,
        "artifact_dir": rel_artifact_dir,
        "created_files": created_files,
        "current_phase": 2,
    }


def find_epic_subtask_specs(
    epic_dir_or_id: str,
    task_filter: Optional[str] = None,
    wave_filter: Optional[str] = None,
    project_root: Optional[str] = None,
) -> List[str]:
    """Finds subtask markdown files inside an epic's `tasks/` directory matching optional task ID or wave filters."""
    if not project_root:
        project_root = get_project_root()

    epics_base = get_docs_path("epics", project_root)
    candidates = [
        epic_dir_or_id if os.path.isabs(epic_dir_or_id) else os.path.join(project_root, epic_dir_or_id),
        os.path.join(epics_base, epic_dir_or_id),
    ]
    if os.path.isdir(epics_base):
        for entry in sorted(os.listdir(epics_base)):
            if epic_dir_or_id.lower() in entry.lower():
                candidates.append(os.path.join(epics_base, entry))

    epic_dir = next((c for c in candidates if os.path.isdir(c)), None)
    if not epic_dir:
        return []

    tasks_dir = os.path.join(epic_dir, "tasks")
    if not os.path.isdir(tasks_dir):
        return []

    matched = []
    for fname in sorted(os.listdir(tasks_dir)):
        if not fname.endswith(".md"):
            continue
        full_p = os.path.join(tasks_dir, fname)
        if task_filter and task_filter.lower() not in fname.lower():
            continue
        if wave_filter is not None:
            with open(full_p, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read(1000)
            if not re.search(rf"Wave\s*{re.escape(str(wave_filter))}\b", txt, re.IGNORECASE):
                continue
        matched.append(full_p)

    return matched


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Optional On-Demand Subtask Activator: initializes active SDLC task(s) from decomposed Epic specs."
    )
    parser.add_argument("--spec", help="Path to a specific subtask spec markdown file (e.g. docs/epics/.../tasks/TASK-101.md)")
    parser.add_argument("--epic", help="Epic ID or directory name inside docs/epics/")
    parser.add_argument("--task", help="Filter by specific Task ID inside the epic (e.g. TASK-101)")
    parser.add_argument("--wave", help="Filter by specific Wave number inside the epic (e.g. 0, 1, 2)")
    parser.add_argument("--all", action="store_true", help="Activate all subtask specs inside the specified --epic")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing task.md if already present")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")

    args = parser.parse_args()
    project_root = get_project_root()

    target_specs: List[str] = []
    if args.spec:
        target_specs = [args.spec]
    elif args.epic:
        if not (args.task or args.wave is not None or args.all):
            print(
                json.dumps(
                    {
                        "status": "error",
                        "message": "When using --epic, specify --task <ID>, --wave <N>, or --all (activation is opt-in).",
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            sys.exit(1)
        target_specs = find_epic_subtask_specs(
            args.epic, task_filter=args.task, wave_filter=args.wave, project_root=project_root
        )
    elif args.task:
        found_spec = find_epic_subtask_spec_by_task_id(args.task, project_root=project_root)
        if found_spec:
            target_specs = [found_spec]
    else:
        parser.print_help()
        sys.exit(1)

    if not target_specs:
        print(
            json.dumps(
                {"status": "error", "message": "No matching subtask specification files found."},
                indent=2,
                ensure_ascii=False,
            )
        )
        sys.exit(1)

    results = [
        activate_subtask_spec(sp, project_root=project_root, overwrite=args.overwrite)
        for sp in target_specs
    ]
    all_ok = all(r.get("status") == "success" for r in results)
    payload = {
        "status": "success" if all_ok else "partial_error",
        "activated_count": sum(1 for r in results if r.get("status") == "success"),
        "results": results,
    }

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for r in results:
            if r.get("status") == "success":
                print(f"[OK] Activated {r['task_id']} ({r['title']}) -> {r['artifact_dir']} (Phase 2 Ready)")
            else:
                print(f"[ERROR] {r.get('message')}", file=sys.stderr)

    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
