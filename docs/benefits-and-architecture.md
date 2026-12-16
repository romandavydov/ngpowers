# Плюсы NGPowers в деталях и внутренняя механика работы

Большинство трудностей при разработке и эксплуатации с ИИ-агентами сводятся к 6 повторяющимся сбоям: **переполнение контекста** («Lost in the Middle»), **рассинхронизация документации и кода** (Spec Drift), **конфликты между параллельными агентами**, **иллюзорно зелёные тесты** (тесты-пустышки и удаление ассертов), **неконтролируемые мутации в продакшене** и **деградация инженерной экспертизы команды**.

Ниже описано, за счёт каких конкретных механизмов в коде NGPowers решает каждую из этих проблем.

---

## 1. 4-уровневая фильтрация контекста и экономия токенов

Загрузка всего файла `prd.md`, целых исходников по 800 строк и сырого вывода `go test` / `pytest` / `tsc` быстро сжигает лимит контекстного окна и резко снижает точность рассуждений модели. В NGPowers используется многоступенчатое сжатие до попадания данных в промпт.

| Инструмент / Скрипт | Что делает | Эффект |
| :--- | :--- | :--- |
| [context_slice.py](../skills/ngpowers-coder/scripts/context_slice.py) (`ngpowers context-slice`) | Извлекает из `purpose.md`, `prd.md` и `task.md` только разделы, релевантные текущей фазе (`0–4`) и роли (`--service` / frontend / backend) | Фронтенд-агент получает UI-контракты и маршруты API, не читая SQL DDL-миграции |
| [repo_skeletonizer.py](../scripts/repo_skeletonizer.py) (`ngpowers repo-skeletonizer`, `ngpowers code-map`), [compact_code_context.py](../skills/ngpowers-coder/scripts/compact_code_context.py) | AST-анализ оставляет импорты, типы, интерфейсы, классы и сигнатуры функций с docstring, отбрасывая тела методов; `code-map` сохраняет постоянный индекс в `.ngpowers/code_map/` | Уменьшает объём крупных файлов (`>300` строк) на **70–85%** |
| Триаж-раннеры (`triage_go.py`, `triage_rust.py`, `triage_csharp.py`, `triage_frontend.py`, `triage_qa.py`, `triage_security.py`), [ops_triage.py](../scripts/ops_triage.py) и [run_compact.py](../scripts/run_compact.py) (`ngpowers run-compact`) | Запускают сборку, тесты или анализируют логи в подпроцессе и возвращают компактный JSON с **топ-3 ошибками** (для Ops `<40` строк; `run-compact` пишет полный лог в `.ngpowers/logs/` и печатает последние `30` строк ошибок) | Предотвращает засорение диалога тысячами строк зелёных или повторяющихся логов |
| [state_db.py](../scripts/state_db.py) (`get_unified_context_summary`), [scratchpad_manager.py](../scripts/scratchpad_manager.py), [memory_bank.py](../skills/ngpowers-coder/scripts/memory_bank.py) | Формируют единый снимок задачи (`<250` токенов) и разделяют память на долговременную (`activeContext.md` + Micro-ADR) и кратковременную (`scratchpad.md` на задачу) | Следующая сессия агента восстанавливает контекст за 1 вызов без перечитывания всей истории |
| **CLI-First + Core/Compact MCP + Lean Roster** ([mcp_server.py](../scripts/mcp_server.py), [profile_manager.py](../scripts/profile_manager.py)) | По умолчанию `mcp_mode: core` (`4–6` ключевых фасадов с `Literal` enum `action`; доступны также `compact` на `7–13` тулов и `off` — чистый CLI), `agent_roster: lean` (`≤ 4` ролевых субагентов) и `include_admin_skills: false` | Сокращает накладные расходы схем и Turn-0 промпта в **5–8×** без потери функциональности |
| **Language Policy (`Agent Layer = EN` / `Human Layer = RU`)** в [rules/ngpowers.mdc](../rules/ngpowers.mdc) и `52` `SKILL.md` | Все агентские инструкции, правила, профили ролей, handoffs и security-карточки написаны на лаконичном английском, а пользовательский чат и проектная документация (`README.md`, `docs/`, `purpose.md`/`prd.md`/`service_spec.md`) остаются на русском | Сокращает расход токенов системного/скиллового слоя на **~41% (~56.7k токенов)** и повышает точность соблюдения гейтов |

### Как это выглядит на практике
```mermaid
flowchart LR
    RAW["Сырой код (>500 строк) + Логи сборки (3000 строк) + Полный PRD"]
    SLICE["context_slice + repo_skeletonizer + triage_*"]
    DB["state.db + scratchpad.md (<250 токенов)"]
    AGENT["Контекст агента (только сигнатуры, топ-3 ошибки, текущая фаза)"]

    RAW --> SLICE --> AGENT
    DB --> AGENT
```

---

## 2. Живые спецификации SDD 2.0 и Zero Spec Drift

В классических процессах `docs/` устаревает через неделю после релиза. В NGPowers документация становится проверяемым контрактом:

* **Обязательные Ground Truth ссылки (`file:///`):** валидаторы [validate_prd.py](../skills/ngpowers-prd-generator/scripts/validate_prd.py) и [validate_spec.py](../scripts/validate_spec.py) проверяют, что каждая ссылка `` `[компонент](file:///path/to/file)` `` физически существует в репозитории.
* **Две топологии спецификаций:** для небольшого сервиса достаточно одного `service_spec.md` (или `frontend_spec.md`), а для больших доменов — декомпозиция по бизнес-возможностям `<service>/specs/<capability>.spec.md` с YAML frontmatter и сценариями `### [SCN-*]` (`Given / When / Then`) + опциональным режимом `--rfc2119` (`MUST` / `SHALL`).
* **Дельта-спецификации (`.delta.md`) и Current State Only (без ченджлога в спеке):** при изменении сервиса агент описывает только директивы мутации (`[ADDED]`, `[MODIFIED]`, `[REMOVED]`, либо `[DEPRECATED]` для sunset-окна) в папке задачи (`docs/active/<task_id>/`). Живые спецификации отражают только текущее состояние без истории изменений (историю хранит Git, причины решений — `Micro-ADR`, релизные заметки — `CHANGELOG.md`). Перед слиянием:
  * `ngpowers spec-diff --task <ID>` показывает предпросмотр диффа будущей спецификации (добавления, перезапись на месте и удаление `[REMOVED]`).
  * `ngpowers validate-delta --task <ID>` (`validate_delta_compliance.py`) отлавливает файлы, изменённые вне рамок `prd.md` (Scope Creep), а `ngpowers validate-spec` предупреждает о секциях ченджлога внутри живых спек (`IN_SPEC_CHANGELOG_DETECTED`).
  * `ngpowers sync-delta-spec` / `ngpowers archive` применяет директивы дельты к базовому `service_spec.md` или `*.spec.md` (включая физическое удаление `[REMOVED]`-сценариев и обновление/удаление строк топологии в `sync_service_spec.py`).
* **Детекция дрейфа (`detect_spec_drift.py`) и анти-слоп линтер ([check_doc_slop.py](../skills/ngpowers-doc-craft/scripts/check_doc_slop.py)):** сопоставляет git-таймстампы кода и спецификаций, ищет файлы реализации без ссылок из `service_spec.md`, а также проверяет RU/EN-документацию (`ngpowers check-doc-slop`, настройка `documentation.anti_slop: {mode, max_score}`) на канцелярит, кальки и голословные утверждения.
* **Zero-duplication трек `epic_slice` и бюджеты размеров (`documentation.size_budgets`):** при декомпозиции эпика `activate_subtask.py` создаёт только компактный `task.md` со ссылкой `source_spec` на спеку в `docs/epics/` (без дублирования `purpose.md`/`prd.md`), а `ngpowers run-preflight` проверяет дрейф файлов и пост-спек коммиты до старта Фазы 3. Размеры всех артефактов ограничены конфигом (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`).
* **Шаблоны и валидаторы выровнены:** эталоны [templates/prd.md](../templates/prd.md), [templates/service_spec.md](../templates/service_spec.md), [templates/frontend_spec.md](../templates/frontend_spec.md), [templates/intent_lite.md](../templates/intent_lite.md) и [templates/walkthrough.md](../templates/walkthrough.md) сразу содержат нужную структуру (`mermaid`-диаграммы, YAML frontmatter и разделы без воды).

---

## 3. Параллельная разработка без конфликтов в Git Worktrees

Когда несколько агентов или разработчик с фоновыми задачами работают в одном рабочем дереве, постоянные `git checkout` и `stash` ломают контекст и тесты.

* **Физическая изоляция веток ([manage_worktree.py](../scripts/manage_worktree.py)):** каждая задача разворачивается в `.ngpowers/workspaces/<branch-name>` с единым `artifact_dir` и ссылкой на общую `state.db` основного репозитория.
* **Передача лёгких треков и polyrepo `fast-track`:** `fast_track_change.py` и `hotfix_gate.py` явно передают `track="fast_track"` / `track="hotfix"` в `spawn_worktree`, а в polyrepo-воркспейсах `fast-track` принимает `--repo-dir` (или выводит целевое репо из `--file`), перед слиянием чистит кэши и коммитит изменения без ложных блокировок Фазы 4.
* **Автоподготовка среды и общие кэши (polyrepo + monorepo):** `node_modules` изолируется по `worktrees.node_modules_mode: "auto"` (CoW / hardlinks с перепривязкой `.pnpm`), пробрасываются `.venv`/`venv` и `vendor` через junction/симлинк, подключаются общие кэши Rust (`CARGO_TARGET_DIR` / `sccache`, включая вложенные Cargo workspace), смещаются порты `.env`, lockstep-зависимости связываются флагом `--link-task <comp>=<dep>`, а `--service <name> --sparse` включает `sparse-checkout`.
* **Радар пересечений, волновое слияние и `Spec Store`:** `ngpowers worktree overlaps` предупреждает о конфликтах до `merge`, `ngpowers worktree merge-wave --tasks ...` сливает параллельную волну, `ngpowers store acquire-lock` блокирует общую capability, а polyrepo git-гарды не дают спавнить worktree мимо целевого компонента.

---

## 4. Многослойные честные гейты качества (Anti-Slop Verification)

Обычный ИИ-агент склонен ослаблять ассерты, пропускать упавшие тесты или коммитить заглушки, чтобы отрапортовать «всё зелёное». В NGPowers верификация отделена от генерации кода:

* **Анти-фейковый сканер ([validate_test_honesty.py](../scripts/validate_test_honesty.py)):** за `<0.5s` находит в тестах `t.Skip()`/`pytest.mark.skip`, тесты без единого `assert` / `expect`, подмены на заглушки и чистку БД вместо реального сценария.
* **Матрица трассируемости ([traceability_engine.py](../scripts/traceability_engine.py)):** связывает сценарии из спецификаций с реальными тестовыми функциями в `tests/` и показывает требования без покрытия тестами.
* **Adversarial Code Review ([run_code_review.py](../scripts/run_code_review.py)):** инспектирует `git diff` на проглатывание ошибок (`except: pass`, `_ = err`), отсутствие таймаутов и удаление существующих тестов.
* **CISO 2026 Security Scanner ([security_owasp_scan.py](../skills/ngpowers-security-ciso/scripts/security_owasp_scan.py)):** статически отлавливает секреты (включая AI/Cloud токены и номера банковских карт с проверкой алгоритмом Луна), SQL/LDAP/Command-инъекции, отключение TLS (`InsecureSkipVerify`), небезопасный JWT и `:latest` в `Dockerfile`, распознаёт Rust-модули тестов (`tests.rs`, `*_test.rs`) с безопасным маскированием `#[cfg(test)]` и корректно работает внутри `.ngpowers/workspaces/*`, опираясь на агентные карточки инвариантов [templates/security/INDEX.md](../templates/security/INDEX.md).
* **AST Diff-Mutation Testing ([mutation_runner.py](../skills/ngpowers-mutation-testing/scripts/mutation_runner.py)):** локально мутирует только изменённые строки с AST-сужением импортируемых тестов, автоподхватом `.ngpowers/mutation.yml` и жёсткими лимитами `--baseline-timeout` / `--max-duration`.
* **Diff-First верификация и Risk-Adaptive CISO:** `validate_verify.py`, `validate_test_honesty.py` и `detect_spec_drift.py` в первую очередь проверяют затронутые задачей файлы (`git diff`), а [security_surface_mapper.py](../scripts/security_surface_mapper.py) с [validate_security_audit.py](../scripts/validate_security_audit.py) при `security.risk_adaptive: true` автоматически повышают аудит до ASVS L3 на высокорисковых диффах (`high_risk_path_patterns`) и облегчают проверку на UI/доках.
* **Гибридный аудит навыков ([skill_audit.py](../scripts/skill_audit.py)):** проверяет все `SKILL.md` и их скрипты движком `SPEC/ERR/HON/SEC` + внешними сканерами (`SkillSpector`, `cisco-skill-scanner`), игнорирует пользовательские `data/` внутри локальных скиллов, контролирует целостность через SHA-256 lockfile и запускается в `.githooks/pre-push`.
* **Circuit Breaker ([track_token_budget.py](../skills/ngpowers-coder/scripts/track_token_budget.py)) & Self-Heal ([self_heal_runner.py](../scripts/self_heal_runner.py)):** ограничивают бесполезные циклы перегенерации (`>5` неудачных попыток на фазе останавливают задачу и передают диагностику разработчику).

---

## 5. Flow Engine, Policy Engine и Agent Control Plane (ACP `R0–R5`)

Для команд со строгими требованиями к контролю NGPowers предоставляет три взаимосвязанных декларативных движка без внешних зависимостей:

1. **Declarative YAML Flow Engine ([flow_engine.py](../scripts/flow_engine.py)):** `8` встроенных графов (`product-discovery`, `full-sdd`, `lite`, `fast-track`, `hotfix`, `pslc-triage`, `pslc-change-release`, `pslc-service-onboarding`) с петлями возврата (`on_rework`), передачей управления человеку (`takeover` / `resume`) и журналом узлов Run Console в `.ngpowers/runs/`.
2. **Policy Engine ([policy_engine.py](../scripts/policy_engine.py)):**
   * Точки контроля `PREVENT` -> `DETECT` (`guardian_check`) -> `ENFORCE`.
   * 6 базовых политик в [default_policies.yml](../templates/policies/default_policies.yml): `POL-SEC-001` (секреты и HIGH/CRITICAL уязвимости), `POL-ARCH-001` (валидность спецификаций), `POL-QUAL-001` (открытые QA-дефекты и честность тестов), `POL-GOV-001` (обязательный `accountable_human` на `strict`), `POL-OPS-001` (план отката `rollback_plan_ref` в каталоге сервисов на `strict`) и `POL-PROD-001` (доказательность бэклога и проверка KPI после релиза).
   * 3 явные развилки разрешения нарушений (`fix`, `risk_acceptance` со строгой датой `YYYY-MM-DD`, `policy_tech_debt`) и тампер-очевидный журнал `.ngpowers/audit.jsonl` на базе SHA-256 хэш-цепочки (`ngpowers policy verify-audit`).
3. **Agent Control Plane ([acp_gate.py](../scripts/acp_gate.py)):**
   * Матрица уровней автономии `R0–R5` в зависимости от среды (`local` / `stage` / `prod`), обратимости (`reversible` / `irreversible`) и наличия `rollback_plan`.
   * Выдача непустых HITL-токенов подтверждения (`acp approve`), пост-проверка после действия (`acp verify`) и мгновенный глобальный Kill-Switch (`acp revoke --scope all`), блокирующий все мутирующие вызовы CLI/MCP при сохранении read-only диагностики.

---

## 6. Замкнутый цикл `PDLC <-> AI-PSLC` и защита от деградации навыков

Разработка и эксплуатация в большинстве команд разорваны: инцидент чинят ночью, а спецификация и регрессионный тест остаются прежними.

```mermaid
flowchart LR
    REL["Релиз фичи (PDLC Phase 4)"] -->|"ngpowers bridge publish-readiness"| PKG["OpsReadinessPackage + ChangePassport"]
    PKG -->|"Подсказка триажу и runbooks"| OPS["Эксплуатация (AI-PSLC)"]
    OPS -->|"Инцидент / Runbook Gap"| FDB["ngpowers bridge emit-feedback"]
    FDB -->|"Автогенерация [ADDED] SCN-OPS-*"| DELTA["docs/active/OPS-.../*.delta.md + Knowledge Mesh"]
    DELTA -->|"В следующий спринт PDLC"| REL
```

* **Безопасные Runbooks ([runbook_engine.py](../scripts/runbook_engine.py)):** динамически предложенные агентом runbooks создаются в статусе `CANDIDATE`, не допускаются к живому выполнению без `--dry-run` и `--approver`, никогда не трогают `protected_processes` (например `postgres`, `sshd`) и автоматически деградируют обратно в HITL при 2 подряд провалах (canary demotion).
* **Профилактика атрофии навыков, дедупликация Knowledge Mesh и прагматичные PSLC-хуки:** [drill_tracker.py](../scripts/drill_tracker.py) учитывает долю ручных задач (`manual_task` / `no_ai_drill`), события `knowledge_node_upserted` дедуплицируются по content hash (исключая лишний event churn), а прагматичные PSLC-хуки подсказывают gaps без избыточного шума.

---

## 7. Безопасность самого фреймворка и надёжность среды исполнения

В ходе аудита и доработок `v2.0.0` сам инструментарий NGPowers был усилен по принципу defense-in-depth:

* **Единый Kill-Switch и Guardrails в FastMCP ([mcp_server.py](../scripts/mcp_server.py)):** активный `acp revoke --scope all` перехватывает не только worktree/runbook-скрипты, но и bridge, `task_lifecycle`, `record_adr`, `ngpowers_begin_task`, `ngpowers_checkpoint`, а `GuardrailsMiddleware.sanitize_input()` защищает от prompt-injection и утечек PII/секретов как в `run_script()`, так и в прямых Python-инструментах MCP.
* **Защита от Path Traversal и Command Injection:** идентификаторы `task_id` и `runbook_id` проходят `validate_safe_identifier()` и `ensure_within_root()` ([load_config.py](../scripts/load_config.py)), имена веток — `_validate_branch_name()`, а системные вызовы Git и утилит переведены на списочную передачу аргументов (`shell=False`).
* **Надёжная кроссплатформенная среда:**
  * SQLite в [state_db.py](../scripts/state_db.py) работает в режиме `WAL` с `timeout=30.0`, `PRAGMA busy_timeout=30000`, `PRAGMA user_version` (кэширование схемы в [state_db_schema.py](../scripts/state_db_schema.py)) и реентрантным контекстным менеджером (`with StateDB(...) as db:`), а события и курсоры вынесены в [state_db_events.py](../scripts/state_db_events.py) (`task_events` outbox, `event_cursors`, оптимистичная блокировка `tasks.version` и `idempotency_key`).
  * Все `subprocess.run(..., text=True)` явно задают `encoding="utf-8", errors="replace"` (защита от сбоев CP1251/CP1252 на Windows).
  * `get_project_root()` игнорирует `$HOME/.ngpowers` и `$NGPOWERS_HOME` при поиске корня вложенного Git-репозитория.
  * Пакет ставится как в editable-режиме (`pip install -e .`), так и как полноценный wheel (`pip install .` через [setup.py](../setup.py) с ресурсами в `share/ngpowers/`).
  * Инсталлятор [install_agent_env.py](../scripts/install_agent_env.py) пишет двойную схему `.vscode/mcp.json` (`mcpServers` + `servers`) и управляет изолированным блоком `.gitignore` без потери пользовательских записей.

---

## 8. Наблюдаемость, AI Product Owner, онтология и портфельный радар

* **Read-Only Observability & AI Product Owner ([observability_connectors.py](../scripts/observability_connectors.py), [backlog_engine.py](../scripts/backlog_engine.py)):** объединяют живые сигналы Prometheus/VictoriaMetrics, Grafana Alerts/Dashboards, Loki, `docs/signals/`, `state.db` и AI-PSLC (`ops_feedback_events` / `problems` / SLO burn) в единый контур `Phase -1` (Opportunity Solution Tree → детерминированный RICE/WSJF → Evidence Gate `POL-PROD-001` → HITL-промоция в `purpose.md` → Post-Release Outcome Review).
* **Метрики и OpenTelemetry ([metrics_exporter.py](../scripts/metrics_exporter.py), [agent_telemetry.py](../scripts/agent_telemetry.py)):** расчёт Lead Time, Deployment Frequency, Change Failure Rate, покрытия спецификациями (`sdd_ratio`), Bus-Factor/SPOF, `outcome_verified_pct`, **Subagent Delegation & ROI** (`delegation_rate_pct`, `scope_violations_total`), **CLI Telemetry & Agent Friction Score** (`cli_error_rate_pct`, `cli_to_mcp_ratio`) и экспорт в JSON, HTML и OTLP.
* **Семантическая онтология ([semantic_context.py](../scripts/semantic_context.py) + [ONTOLOGY.yml](../templates/ONTOLOGY.yml)):** машинно-проверяемый граф сущностей, сервисов и ограничений предметной области.
* **Portfolio Radar ([portfolio_radar.py](../scripts/portfolio_radar.py)):** агрегирует активные задачи, просроченные политики, уязвимости и блокировки сразу по нескольким репозиториям.

---

## 9. Lean Harness (`v2.2.0`): CLI-First, мульти-IDE хуки, Scope Guard и авто-evals

Чтобы длительные сессии агента не деградировали из-за раздутых инструкций, старых логов и прямых правок мимо worktree и скоупа подзадачи, в NGPowers встроен детерминированный слой управления харнесом:

* **Мульти-IDE хуки ([agy_hooks.py](../scripts/agy_hooks.py)), Scope Guard ([handoff_dispatcher.py](../scripts/handoff_dispatcher.py)) и least-privilege субагенты ([install_agent_env.py](../scripts/install_agent_env.py)):** инсталлятор поддерживает `--env antigravity | claude | cursor | opencode | gigacode`. Для Antigravity, Claude Code (`.claude/settings.json`) и Cursor (`.cursor/hooks.json`) подключаются портативные хуки `ngpowers agy-hooks --format <ide> --event ...`: `SessionStart` выдаёт компактную сводку `≤ 12` строк, а `PreToolUse` проверяет `.ngpowers_handoff.json` для **аппаратного Scope Guard** (`in_scope_files` / `out_of_scope_files`), блокирует правки кода мимо worktree при `worktrees.mandatory: true`, перехватывает шумные команды под `run-compact` и деструктивные вызовы. Независимо от IDE (включая GigaCode без хуков) `ngpowers dispatch complete` выполняет **post-hoc `git diff` Scope Audit** по реальным изменённым файлам. При сбое парсинга хук работает в режиме fail-open, не блокируя IDE.
* **Turn-0 аудит, CLI-аналитика и очистка контекста ([context_audit.py](../scripts/context_audit.py)):** `ngpowers context-audit` контролирует пороги `context_budget:` в `config.yml` — размер `AGENTS.md`/`GEMINI.md`/`CLAUDE.md`, триггерные правила, объём описаний навыков, режим MCP (`core` 4–6 тулов по умолчанию / `compact` / `off`), число статических субагентов, битые ссылки `file:///`, устаревшую память, bloat по worktrees/skills/артефактам, неиспользуемые MCP-инструменты и **CLI Friction Rate** (`cli.*` спаны из `telemetry.jsonl`). `ngpowers prune-context --dry-run | --apply` очищает выявленный мусор.
* **Ротация логов и гигиена воркспейсов ([hygiene.py](../scripts/hygiene.py)):** `ngpowers hygiene` сжимает `.jsonl`-логи (`audit.jsonl`, `telemetry.jsonl` и др.) больше `5.0 MB` в `.gz` и удаляет пустые брошенные поддиректории в `.ngpowers/workspaces/`, не затрагивая активные Git-ворктри и каталоги кэша.
* **Автопроверка харнеса, `ngpowers test` и `context_health` ([harness_eval.py](../scripts/harness_eval.py), [run_tests.py](../scripts/run_tests.py), [metrics_exporter.py](../scripts/metrics_exporter.py)):** автоматически обновляет `.ngpowers/code_map/`; `ngpowers harness-selftest` / `ngpowers harness-eval` проверяет встроенные инварианты (Turn-0 бюджеты, контракт MCP-фасадов, поведение `agy_hooks.py`, анти-поллинг и `circuit_breaker.max_parallel_dev_subagents` = `5`) и сценарии `.ngpowers/evals/*.yml` (`file_budget`, `hook_decision`, `command`); `ngpowers test --fast | --all --parallel 4` запускает тесты фреймворка с буферизацией логов, а `ngpowers metrics export` включает `context_health`, `cli_telemetry` и `delegation`. Подробнее — в [Кейсе 10](cases/10-lean-harness-context-budget-and-hooks.md).
