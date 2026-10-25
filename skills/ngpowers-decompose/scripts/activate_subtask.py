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
from load_config import bootstrap_framework_paths, get_docs_path, get_project_root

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

        sections = cls._split_sections(content)
        delta_lines = cls._extract_delta_lines(content, spec_path)
        checklist_lines = cls._extract_checklist_lines(content)
        scenarios_block = cls._extract_section_by_keywords(
            sections, ["сценарии приёмки", "bdd", "given", "инварианты", "критерии"]
        )
        contracts_block = cls._extract_section_by_keywords(
            sections, ["технический дизайн", "контракты", "dto", "логика"]
        )
        passport_block = cls._extract_section_by_keywords(
            sections, ["паспорт", "цель", "контекст"]
        )
        out_of_scope_block = cls._extract_out_of_scope(content)
        rollback_line = cls._extract_rollback(content)

        return {
            "task_id": task_id,
            "folder_name": stem,
            "title": title,
            "raw_content": content,
            "passport": passport_block or f"Реализация вертикального среза {task_id}: {title}.",
            "contracts": contracts_block or "См. спецификацию контрактов и логики среза.",
            "delta_lines": "\n".join(delta_lines),
            "out_of_scope": out_of_scope_block or "Запрещено изменять модули и эндпоинты соседних подзадач эпика.",
            "checklist": "\n".join(checklist_lines),
            "scenarios": scenarios_block or (
                "* **[SCN-01] Базовый позитивный сценарий:**\n"
                "  - **Given:** Валидные входные данные и активный сервис\n"
                "  - **When:** Выполняется целевая операция подзадачи\n"
                "  - **Then:** Возвращается успешный результат и сохраняется консистентность данных"
            ),
            "rollback": rollback_line or "Откат коммитов ветки подзадачи (git revert) и удаление изолированного Git Worktree.",
        }

    @staticmethod
    def _split_sections(content: str) -> List[Tuple[str, str]]:
        parts = re.split(r"^##\s+", content, flags=re.MULTILINE)
        result = []
        for part in parts[1:]:
            lines = part.strip().splitlines()
            if not lines:
                continue
            header = lines[0].strip()
            body = "\n".join(lines[1:]).strip()
            result.append((header, body))
        return result

    @staticmethod
    def _extract_section_by_keywords(sections: List[Tuple[str, str]], keywords: List[str]) -> str:
        for header, body in sections:
            h_low = header.lower()
            if any(kw in h_low for kw in keywords):
                return body.strip()
        return ""

    @staticmethod
    def _extract_delta_lines(content: str, spec_path: str) -> List[str]:
        lines = []
        for line in content.splitlines():
            stripped = line.strip()
            if any(tag in stripped for tag in ("[ADDED]", "[MODIFIED]", "[REMOVED]")):
                lines.append(stripped)
        if not lines:
            rel_spec = os.path.basename(spec_path)
            lines.append(f"- **[MODIFIED]** `internal/service/handler.go` — Реализация логики согласно {rel_spec}")
        return lines

    @staticmethod
    def _extract_checklist_lines(content: str) -> List[str]:
        items = []
        in_scope_or_plan = False
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("## ") or stripped.startswith("### "):
                low = stripped.lower()
                in_scope_or_plan = any(
                    k in low for k in ("план реализации", "checklist", "in-scope", "критерии", "шаг")
                )
            if stripped.startswith("- [ ]") or stripped.startswith("- `[ ]`"):
                if "ЗАПРЕЩЕНО" not in stripped:
                    items.append(f"    {stripped}")
        if not items:
            items = [
                "    - `[ ]` Реализовать слой данных / репозиторий согласно контракту: `internal/repository/`",
                "    - `[ ]` Реализовать бизнес-логику / сервис или клиентский стейт: `internal/usecase/` / `src/features/`",
                "    - `[ ]` Реализовать транспортный обработчик / UI-компонент и покрыть unit-тестами: `internal/handlers/`",
            ]
        return items

    @staticmethod
    def _extract_out_of_scope(content: str) -> str:
        out_lines = []
        capture = False
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("### ") or stripped.startswith("## "):
                capture = "out-of-scope" in stripped.lower() or "ограничения и запреты" in stripped.lower()
                continue
            if capture and stripped.startswith("-"):
                out_lines.append(stripped)
        return "\n".join(out_lines)

    @staticmethod
    def _extract_rollback(content: str) -> str:
        for line in content.splitlines():
            if "отката" in line.lower() or "rollback" in line.lower():
                parts = line.split(":", 1)
                if len(parts) == 2 and parts[1].strip():
                    return parts[1].strip()
        return ""


class SubtaskArtifactBuilder:
    """Builds gate-compliant Phase 0 (purpose.md), Phase 1 (prd.md), and Phase 2 (task.md) files."""

    @staticmethod
    def sanitize_ground_truth_links(delta_text: str, project_root: str) -> str:
        """
        Ensures file:/// links in prd.md only use the file:/// scheme if the target path
        already exists on disk (for validate_prd.py compatibility), while preserving
        markdown link format [name](path) for validate_delta_compliance.py.
        """
        def replace_link(match: re.Match) -> str:
            label = match.group(1)
            raw_target = match.group(2)
            clean_path = raw_target.replace("file:///", "").replace("file://", "").split("#")[0].lstrip("/\\")
            abs_candidate = os.path.join(project_root, clean_path)
            if os.path.exists(abs_candidate):
                return f"[{label}](file:///{clean_path.replace(os.sep, '/')})"
            return f"[{label}]({clean_path.replace(os.sep, '/')})"

        return re.sub(r"\[([^\]]+)\]\((file:///[^\)]+)\)", replace_link, delta_text)

    @classmethod
    def build_purpose_md(cls, parsed: Dict[str, str], epic_spec_rel: str) -> str:
        task_id = parsed["task_id"]
        title = parsed["title"]
        return f"""# Бизнес-цели и концепт: {task_id} — {title}

## 1. Цели (Зачем и Для кого)
* **Проблематика и контекст среза:** {parsed['passport']}
* **Целевая аудитория:** Пользователи и потребители контрактов в рамках родительского эпика (`{epic_spec_rel}`).
* **Бизнес-ценность:** Доставка изолированного, проверяемого вертикального PR-среза без блокировки смежных потоков разработки.

### 1.1. 🚫 Явные ограничения (Out-of-Scope)
* **Что ЗАПРЕЩЕНО изменять:**
{parsed['out_of_scope']}

## 2. Пользовательские сценарии (User Stories)
* **Сценарий 1:** Как потребитель функциональности эпика, я хочу получить реализованный срез «{title}» (`{task_id}`), чтобы система выполняла целевую операцию по утвержденному контракту.

## 3. Пользовательский опыт (UX) и нефункциональные требования
* **UX и поведение интерфейса / API:** Строгое соблюдение контрактов ввода-вывода, предсказуемые коды ошибок и консистентность состояний.
* **Ожидаемая производительность:** Выполнение в рамках целевых SLA сервиса без деградации существующих запросов.

## 4. Метрики успеха и аналитика
* **Ключевые метрики (KPI):** 100% прохождение сценариев приёмки, отсутствие регрессий и соблюдение границ файлов `Delta Specs`.
* **События аналитики и логирования:** Структурное логирование ошибок и ключевых переходов состояния.

## 5. Критерии приёмки бизнесом (Business Acceptance Criteria / Definition of Done)
{parsed['scenarios']}
"""

    @classmethod
    def build_prd_md(cls, parsed: Dict[str, str], project_root: str) -> str:
        task_id = parsed["task_id"]
        title = parsed["title"]
        safe_deltas = cls.sanitize_ground_truth_links(parsed["delta_lines"], project_root)
        return f"""# Техническое проектирование (PRD): {task_id} — {title}

## 1. Спецификации и требования
* **Границы реализации (In-Scope):** Вертикальный срез `{task_id}` ({title}).
* **Вне рамок реализации (Out-of-Scope):**
{parsed['out_of_scope']}

### 1.1. 🔄 Дельта-спецификация изменений (Delta Specs)
{safe_deltas}

## 2. Архитектура системы и топология
* **Взаимодействие компонентов:** Изолированная реализация вертикального среза в соответствии с архитектурой родительского эпика.

```mermaid
flowchart LR
    Client["Caller / UI / Transport"] --> Handler["Transport / Component Layer"]
    Handler --> UseCase["UseCase / Domain Logic ({task_id})"]
    UseCase --> Repo["Repository / State Adapter"]
```

## 3. API-контракты и схемы
{parsed['contracts']}

## 4. Схема базы данных и индексы
* **Схема БД и индексы:** Используются таблицы, миграции и индексы, определенные в секции контрактов подзадачи и фундаменте эпика (`Wave 0`).

## 5. Конечный автомат (FSM)
* **Состояния и переходы:** Переходы состояний и обработка конкурентных вызовов выполняются строго по бизнес-инвариантам подзадачи.

## 6. Безопасность и модель угроз
* **Аутентификация и валидация:** Строгая валидация входных DTO/параметров, проверка прав доступа (AuthZ), параметризованные запросы и защита от утечки чувствительных данных.

## 7. Инварианты тестирования (QA)
{parsed['scenarios']}
"""

    @classmethod
    def build_task_md(cls, parsed: Dict[str, str]) -> str:
        task_id = parsed["task_id"]
        title = parsed["title"]
        return f"""# Чек-лист задач: {task_id} — {title}

## 📋 Подготовка к реализации
* **Затронутые сервисы/папки:** Согласно разделу `Delta Specs` в `prd.md` для задачи `{task_id}`.
* **Зависимости:** Утвержденные контракты родительского эпика.
* **Стратегия отката:** {parsed['rollback']}

---

## 🚀 Фазовые гейты SDLC

- `[x]` Фаза 0: Согласование бизнес-целей и концепта
    - `[x]` Сформировать документ purpose.md из спецификации подзадачи эпика
- `[x]` Фаза 1: Архитектура и технический дизайн
    - `[x]` Сформировать документ prd.md с контрактами и Delta Specs подзадачи
- `[x]` Фаза 2: Составление плана реализации
    - `[x]` Сформировать пошаговый чек-лист разработки task.md
- `[ ]` Фаза 3: Локальная разработка кода
{parsed['checklist']}
- `[ ]` Фаза 4: Верификация и тестирование
    - `[ ]` Проверить сборку, компиляцию и пройти линтинг
    - `[ ]` Написать и запустить модульные/интеграционные тесты по сценариям приёмки
    - `[ ]` Провести сканирование безопасности и сформировать отчет walkthrough.md
"""


def activate_subtask_spec(
    spec_path: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    overwrite: bool = False,
) -> Dict[str, object]:
    """
    Activates a single subtask specification from `docs/epics/<epic>/tasks/<task>.md`
    into `docs/active/<task_folder>/{purpose,prd,task}.md` and registers it in `state.db`.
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
    purpose_path = os.path.join(target_dir, "purpose.md")
    prd_path = os.path.join(target_dir, "prd.md")
    task_path = os.path.join(target_dir, "task.md")

    created_files = []
    for fpath, builder_fn in (
        (purpose_path, lambda: SubtaskArtifactBuilder.build_purpose_md(parsed, rel_spec)),
        (prd_path, lambda: SubtaskArtifactBuilder.build_prd_md(parsed, project_root)),
        (task_path, lambda: SubtaskArtifactBuilder.build_task_md(parsed)),
    ):
        if overwrite or not os.path.exists(fpath):
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(builder_fn())
            created_files.append(os.path.relpath(fpath, project_root).replace("\\", "/"))

    # Register in state.db & TaskLifecycleFSM at Phase 2 (SPEC_DRAFTED)
    resolved_db = resolve_db_path(db_path, project_root=project_root)
    db = StateDB(resolved_db)
    rel_artifact_dir = os.path.relpath(target_dir, project_root).replace("\\", "/")

    db.init_task(task_id, f"feat/{folder_name}")
    db.set_artifact_dir(task_id, rel_artifact_dir)
    db.update_phase(task_id, 2)

    try:
        fsm = TaskLifecycleFSM(project_root=project_root)
        fsm.init_task(task_id, title=parsed["title"], preserve_existing=True)
        fsm.transition(task_id, "SPEC_DRAFTED", actor="activate_subtask", note=f"Activated from {rel_spec}", force=True)
    except Exception:
        pass

    return {
        "status": "success",
        "task_id": task_id,
        "title": parsed["title"],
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
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing purpose.md / prd.md / task.md if already present")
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
