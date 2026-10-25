---
name: ngpowers-update
description: >
  Актуализировать и обогатить конфигурацию NGPowers, Git-хуки и спецификации проекта до последней версии фреймворка.
  Активировать при запросах: «обнови ngpowers», «update ngpowers», «дообнови проект», «ngpowers update», «актуализируй окружение».
---

# Скилл актуализации, аудит здоровья и обновления NGPowers (Update & Re-Sync Engine)

Этот навык выполняет комплексное неразрушающее обогащение проекта до актуальных стандартов фреймворка NGPowers: неразрушающий аудит конфигурации, обновление Git-хуков, очистка заброшенных ворктри, проверка CISO-безопасности и актуализация спецификаций PSDD.

---

## 🚀 Пошаговый пайплайн актуализации (Update Pipeline)

### 1. Аудит схемы конфигурации и параметров (`config.yml` Schema Drift)
- Загрузить настройки из `.ngpowers/config.yml`. При отсутствии — передать управление [ngpowers-bootstrap](file:///.ngpowers/skills/ngpowers-bootstrap/SKILL.md).
- Проверить наличие обязательных параметров (`git.target_branch: master`, `worktrees.mandatory`, `circuit_breaker`, `ciso_audit`).
- Дописать отсутствующие ключи с безопасными дефолтными значениями, **не перезаписывая кастомные правила пользователя**.

### 2. Прунинг заброшенных ворктри и очистка `state.db` (Garbage Collector)
- Найти осиротевшие директории в `.ngpowers/workspaces/*`, чьи ветки замержены в целевую ветку (`master`/`main`) или удалены из Git, через `ngpowers diagnose --fix-all` и `git worktree prune`.
- Очистить устаревшие записи в `.ngpowers/state.db` для задач, закрытых мимо `archive_task.py`.

### 3. Синхронизация Git-хуков и скриптов автоматизации
- Обновить Python-модули в `scripts/` (`manage_worktree.py`, `load_config.py`, `state_db.py`, `pre_commit_gate.py`, `traceability_engine.py`, `task_lifecycle.py`).
- Переустановить пре-коммит хуки во всех репозиториях воркспейса:
  ```bash
  ngpowers setup-hooks
  ngpowers
  ```

### 4. Контроль Git-игноров и CISO-защита секретов (`.gitignore` & Secret Leaks)
- Проверить наличие служебных папок (`.ngpowers/workspaces/`, `.ngpowers/state.db`, `.ngpowers/telemetry.jsonl`, `bin/`, `tmp/`) в `.gitignore` каждого репозитория.
- Актуализировать правила CISO-сканера (`security_owasp_scan.py` и `run_code_review.py`) для предотвращения утечек API-ключей, JWT и приватных токенов.

### 5. Аудит здоровья зависимостей и рантаймов (Dependency & Tooling Health)
- **Go**: Запустить `go mod tidy` и валидацию `go.mod` во всех обнаруженных Go-сервисах (`services/*`, `cmd/*`).
- **Frontend**: Выполнить аудит `package.json` и проверок безопасности во фронтенд-приложениях (`apps/*`, `web/*`).
- **POSIX Flags**: Выставить права на исполнение (`chmod +x`) на служебные скрипты для Linux/macOS.

### 6. Инкрементальный PSDD-скан кодовой базы и Мастер-индекса
- Сканировать папки `services/*`, `apps/*`, `pkg/*` на появление новых подмодулей или файлов точек входа (`main.go`, `config.go`, `handler.go`) через `ngpowers detect-spec-drift`.
- Актуализировать/создать живые спецификации `<service_path>/service_spec.md` и capability-спецификации `<service_path>/specs/<capability>.spec.md`.
- Обновить корневой Мастер-индекс воркспейса `service_spec.md` и отметку даты последнего обновления.

### 7. Executive Summary & Health Report
- Выдать пользователю наглядный отчёт с перечисленными обновленными элементами, статусом чистки ворктри и целевых веток (`master`/`main`).
