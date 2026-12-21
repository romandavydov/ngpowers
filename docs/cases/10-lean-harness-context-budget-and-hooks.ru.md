[English](10-lean-harness-context-budget-and-hooks.md) | [Русский](10-lean-harness-context-budget-and-hooks.ru.md)

# Кейс 10 (Lean Harness `v2.3.0`): CLI-First, MCP 2.0 (`off` | `resources` | `bridge`), мульти-IDE хуки и Scope Guard

**Контекст команды:** команда использует Antigravity, Cursor, Claude Code, VS Code или GigaCode в крупных репозиториях с длинными агентскими сессиями. Нужно свести стартовый бюджет контекста (Turn-0) к нулю через CLI-First (`mcp_mode: off`), защитить ветку и скоуп подзадач детерминированными хуками и post-hoc `git diff` аудитом, сжимать шумные логи и контролировать качество харнеса и эргономику CLI через `cli_telemetry`.

**Выбранный режим:** любой пресет (`pdlc-*`, `pslc-*`, `e2e-*`) с параметрами по умолчанию (`mcp_mode: off`, `agent_roster: lean`, `include_admin_skills: false`).

---

## Шаг 1. Профиль Lean Harness (`mcp_mode: off`, `agent_roster: lean`, `include_admin_skills: false`)

При установке `ngpowers install --dir . --preset pdlc-standard --env antigravity` (или для мульти-IDE: `--env antigravity claude cursor gigacode`) параметры контекста задаются в `.ngpowers/config.yml` и применяются командой `ngpowers update`:

```yaml
# .ngpowers/config.yml
profile:
  mcp_mode: "off"               # off (CLI-First по умолчанию, 0 тулов) | resources (5 read-only URI) | bridge (ресурсы + 1 мост ngpowers_cli)
  agent_roster: "lean"          # lean (<= 5 ролевых субагентов) | full (все 9)
  include_admin_skills: false   # скрывает 5 редких admin-навыков (bootstrap, diagnostics, update и др.)
```

```bash
# Применить обновлённый профиль к ссылкам навыков, ролям субагентов, хукам и MCP-конфигам
ngpowers update --dir .

# Переключиться на режим read-only MCP Resources или динамического моста поверх --preset:
ngpowers reconfigure --dir . --preset pdlc-standard --mcp-mode resources --agent-roster lean --no-include-admin-skills --org-mode small_team
```

**Как работают вызовы в CLI-First + MCP 2.0:** 100% императивной оркестрации и валидации идёт через единый CLI (`ngpowers begin-task`, `ngpowers checkpoint`, `ngpowers worktree spawn`, `ngpowers dispatch`, `ngpowers db`):

```bash
ngpowers begin-task --task TASK-301 --title "Payment retries" --service backend --json
ngpowers worktree spawn feat/TASK-301 --task-id TASK-301 --title "Payment retries"
ngpowers context-slice --task TASK-301 --phase 3 --json
ngpowers checkpoint --task TASK-301 --file src/api/retry.py --add-fact "Retries capped at 3" --json
```

*(Если клиенту нужен read-only доступ к состоянию без форка subprocess, используйте `--mcp-mode resources` — `5` ресурсов `ngpowers://status`, `ngpowers://tasks`, `ngpowers://task/{task_id}`, `ngpowers://worktrees`, `ngpowers://events/inbox`; для без-терминальных сред доступен `--mcp-mode bridge` с `1` мостом `ngpowers_cli`.)*

---

## Шаг 2. Мульти-IDE хуки (`ngpowers agy-hooks`) и двухуровневый Scope Guard

* Для `--env antigravity` создаются `.agents/plugins/ngpowers-mcp/plugin.json` и `hooks.json` (а `mcp_config.json` создаётся только при `--mcp-mode resources|bridge`), а ролевые профили `.agents/agents/ngpowers-*.md` получают `subagent: true`, `mainAgent: false` и least-privilege `tools:`.
* Для `--env claude` и `--env cursor` инсталлятор добавляет портативные хуки (`ngpowers agy-hooks --format claude|cursor --event ...`) в `.claude/settings.json` и `.cursor/hooks.json` соответственно; `--env gigacode` разворачивает CLI/skills/agents контракт в `.gigacode/` без IDE-хуков.
* `SessionStart` выводит сжатую сводку (`<= 12` строк) активных задач, ворктри и бюджета контекста.
* Профили субагентов ограничивают одновременный fan-out по `circuit_breaker.max_parallel_dev_subagents` (по умолчанию `5`) и запрещают polling-циклы.
* `PreToolUse` включает **аппаратный Scope Guard** по `.ngpowers_handoff.json` (`in_scope_files` / `out_of_scope_files`), блокирует прямые правки кода вне `.ngpowers/workspaces/` при `worktrees.mandatory: true` (разрешая `.ngpowers/`, `.agents/`, `.cursor/`, `.claude/`, `.vscode/`, `docs/` и `.md`/`.mdx`/`.txt`), перехватывает шумные команды гардом под `run-compact` и блокирует опасные команды (`rm -rf .ngpowers`, опционально `kubectl delete pvc|secret`).
* Независимо от IDE (включая GigaCode или обход через shell) `ngpowers dispatch complete` выполняет **post-hoc `git diff` Scope Audit** и фиксирует `scope_violations` / `SCOPE_VIOLATION_REVIEW`.

Поведение хуков настраивается в `.ngpowers/config.yml`:

```yaml
hooks:
  enabled: true
  protect_kubernetes_resources: false # авто-включается при pslc.runtime.mode или любом pslc.environments.<env>.runtime_mode == "kubernetes"
  blocked_command_patterns:
    - pattern: "\\bterraform\\s+destroy\\b"
      reason: "Destructive terraform destroy must be run manually by operator"
  allow_non_worktree_prefixes: [".ngpowers/", ".agents/", ".cursor/", ".claude/", ".vscode/", "docs/"]
  allow_non_worktree_exts: [".md", ".mdx", ".txt"]
```

*(Если установить `hooks.enabled: false` и вызвать `ngpowers update`, файлы `hooks.json` и `run_hook.*` будут удалены. Локальный обработчик `ngpowers agy-hooks` поддерживает `SessionStart`, `PreToolUse`, `PostToolUse` и `Stop` и всегда работает fail-open при сбое парсинга.)*

```bash
# Быстрая локальная проверка мульти-IDE хуков и post-hoc scope guard
ngpowers agy-hooks --format antigravity --event SessionStart
echo '{"toolCall":{"name":"run_command","args":{"CommandLine":"rm -rf .ngpowers"}}}' | ngpowers agy-hooks --format claude --event PreToolUse
ngpowers dispatch prepare --task TASK-301 --role backend --files src/api/ --out-of-scope contracts/ --json
```

---

## Шаг 3. Постоянный индекс символов (`code-map`) и обёртка шумных команд (`run-compact`)

Чтобы агент не перечитывал длинные файлы при каждом обращении и не забивал диалог тысячами строк тестовых логов:

```bash
# 1. Сохранить или автоматически обновить компактный AST-индекс символов компонента в .ngpowers/code_map/backend.md
ngpowers code-map --component backend --max-lines 200 --json

# 2. Запустить шумную команду: полный лог сохранится в .ngpowers/logs/,
#    а в stdout попадут только статус и последние 30 строк с ошибками
ngpowers run-compact --max-error-lines 30 -- pytest tests/
```

---

## Шаг 4. Аудит Turn-0 бюджета, очистка контекста и гигиена (`context-audit`, `prune-context`, `hygiene`)

Пороги контроля задаются в `.ngpowers/config.yml`:

```yaml
context_budget:
  doc_warn_bytes: 16384        # предупреждение для AGENTS.md / GEMINI.md / CLAUDE.md (> 16 KB)
  doc_fail_bytes: 20480        # ошибка в --strict (> 20 KB)
  scoped_rule_warn_bytes: 12288 # лимит для always-on / триггерных правил .agents/rules/*.md
  skill_desc_warn_bytes: 250   # лимит описания одного SKILL.md
  skills_total_warn_bytes: 15360
  skills_total_fail_bytes: 20480
  mcp_tools_warn_count: 5
  static_agents_warn_count: 5
  service_spec_warn_bytes: 30720
  stale_memory_days: 30
  max_log_mb: 5.0
```

```bash
# 1. Полный аудит Turn-0 бюджета, CLI Friction Rate, bloat (worktrees/skills/артефакты), .agents/rules/*.md, битых file:/// ссылок, устаревшей памяти и неиспользуемых MCP-тулов
ngpowers context-audit --strict --json

# 2. Предпросмотр и безопасная очистка (пустые worktree, ротация больших логов)
ngpowers prune-context --dry-run --json
ngpowers prune-context --apply --json

# 3. Регулярная ротация .jsonl > 5.0 MB в .gz и очистка пустых директорий worktree
ngpowers hygiene --rotate-logs --prune-empty-worktrees --max-mb 5.0 --json
```

---

## Шаг 5. Самопроверка харнеса, кастомные evals и метрики `context_health`

Команда `ngpowers harness-selftest` (алиас `ngpowers harness-eval`) проверяет `8` встроенных контрактов харнеса (`turn0_doc_budget`, `turn0_skills_budget`, `context_audit_pass`, `mcp_v2_contract`, `hooks_session_start`, `hooks_pretool_deny_ngpowers_rm`, `hooks_pretool_allow_doc`, `hooks_stop_loop_safe`) и дополнительно прогоняет проектные сценарии из `.ngpowers/evals/*.yml`:

```yaml
# .ngpowers/evals/harness.yml
cases:
  - id: "readme_budget"
    kind: "file_budget"
    path: "GEMINI.md"
    max_bytes: 16384
  - id: "block_prod_drop"
    kind: "hook_decision"
    event: "PreToolUse"
    payload:
      toolCall:
        name: "run_command"
        args:
          CommandLine: "rm -rf .ngpowers"
    expect_decision: "deny"
  - id: "cli_version"
    kind: "command"
    cmd: ["ngpowers", "--version"]
    expect_exit: 0
    expect_stdout_contains: "ngpowers"
```

```bash
# Прогон встроенного selftest + проектных evals из .ngpowers/evals/*.yml
ngpowers harness-selftest
ngpowers harness-eval --json

# Быстрый/полный прогон тестовой матрицы фреймворка с буферизацией логов
# Только в репозитории NGPowers
ngpowers test --fast --parallel 2
ngpowers test --all --parallel 2

# Экспорт DORA + SDD + context_health + cli_telemetry (Friction Rate) + delegation ROI (scope_violations_total)
ngpowers metrics export --format html --output .ngpowers/reports/dora.html
ngpowers dispatch metrics --json

# Проверка кэша зеркал .dev/.ru и переопределений без блокировки хуков и шума в --json stdout
ngpowers network status --json
```

---

## Итог для команды

* Стартовый контекст (Turn-0) остаётся стабильным и компактным даже при росте числа навыков и правил.
* Прямые правки кода мимо worktree и деструктивные команды останавливаются хуком до выполнения, а не постфактум на ревью.
* Размер инструкций, журналов `.jsonl` и работоспособность самого харнеса проверяются детерминированными командами в локальной работе и CI.
