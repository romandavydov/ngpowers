# Кейс 10 (Lean Harness `v2.0.0`): Turn-0 бюджет, компактный MCP, хуки Antigravity, гигиена и авто-evals

**Контекст команды:** команда использует Antigravity (и/или Cursor, Claude Code, VS Code) в крупных репозиториях с длинными агентскими сессиями. Нужно уменьшить стартовый объём контекста (Turn-0), защитить основную ветку и `.ngpowers/` детерминированными хуками, автоматически сжимать логи, чистить брошенные воркспейсы и контролировать качество самого харнеса в CI.

**Выбранный режим:** любой пресет (`pdlc-*`, `pslc-*`, `e2e-*`) с параметрами по умолчанию (`mcp_mode: compact`, `agent_roster: lean`, `include_admin_skills: false`).

---

## Шаг 1. Профиль Lean Harness (`mcp_mode: compact`, `agent_roster: lean`, `include_admin_skills: false`)

При установке `ngpowers install --dir . --preset pdlc-standard --env antigravity` (или настройке через `.ngpowers/config.yml`) параметры поверхности контекста задаются в секции `profile:` и применяются командой `ngpowers update`:

```yaml
# .ngpowers/config.yml
profile:
  mcp_mode: "compact"           # compact (7-13 фасадов) | full (34-76 инструментов)
  agent_roster: "lean"          # lean (<= 4 стековых субагентов) | full (все 9)
  include_admin_skills: false   # скрывает 5 редких admin-навыков (bootstrap, diagnostics, update и др.)
```

```bash
# Применить обновлённый профиль к ссылкам навыков, ролям субагентов и MCP-конфигам
ngpowers update --dir .

# Или задать флаги напрямую (сохраняются поверх --preset):
ngpowers reconfigure --dir . --preset pdlc-standard --agent-roster lean --no-include-admin-skills --org-mode small_team
```

**Как выглядят вызовы MCP в режиме `compact`:** вместо десятков узких схем агент использует единые доменные фасады с `Literal` enum `action` и словарём `params`:

```python
ngpowers_worktree(action="spawn", params={"branch": "feat/TASK-301", "task_id": "TASK-301", "title": "Payment retries"})
ngpowers_context(action="phase", params={"task_id": "TASK-301", "phase": 3})
ngpowers_security(action="surface_map")
```

*(Если нужен прямой доступ к каждому инструменту без фасадов, переключите `profile.mcp_mode: "full"` и выполните `ngpowers update`, либо запустите сервер напрямую с `--mode full`: `ngpowers mcp --profile pdlc --mode full`.)*

---

## Шаг 2. Детерминированные хуки Antigravity (`agy_hooks.py`)

Для `--env antigravity` инсталлятор автоматически генерирует `.agents/plugins/ngpowers-mcp/mcp_config.json` и `.agents/plugins/ngpowers-mcp/hooks.json` с двумя событиями (а также адаптирует профили `.agents/agents/ngpowers-*.md`, добавляя `subagent: true`, `mainAgent: false` и least-privilege `tools:`):
* `SessionStart` — выводит сжатую сводку (`≤ 12` строк) активных задач из `state.db`, числа открытых worktree и предупреждений о превышении бюджета инструкций/логов.
* профили субагентов (`.agents/agents/ngpowers-*.md`) ограничивают одновременный fan-out по `circuit_breaker.max_parallel_dev_subagents` (по умолчанию `3`) и запрещают polling-циклы;
* `PreToolUse` — блокирует прямые правки файлов компонентов вне `.ngpowers/workspaces/` при `worktrees.mandatory: true` (при этом разрешает правки внутри `.ngpowers/`, `.agents/`, `.cursor/`, `.claude/`, `.vscode/`, `docs/` и файлов `.md`/`.mdx`/`.txt`), перехватывает шумные сборочные/тестовые команды гардом под `run-compact`, а также блокирует опасные команды (`rm -rf .ngpowers`, `Remove-Item ... .ngpowers -Recurse`, опционально `kubectl delete pvc|secret`).

Поведение хуков настраивается в `.ngpowers/config.yml`:

```yaml
hooks:
  enabled: true
  protect_kubernetes_resources: false # авто-включается при pslc.runtime.mode == "kubernetes"
  blocked_command_patterns:
    - pattern: "\\bterraform\\s+destroy\\b"
      reason: "Destructive terraform destroy must be run manually by operator"
  allow_non_worktree_prefixes: [".ngpowers/", ".agents/", ".cursor/", ".claude/", ".vscode/", "docs/"]
  allow_non_worktree_exts: [".md", ".mdx", ".txt"]
```

*(Если установить `hooks.enabled: false` и вызвать `ngpowers update`, файлы `hooks.json` и `run_hook.*` будут удалены. Локальный обработчик `agy_hooks.py` поддерживает `SessionStart`, `PreToolUse`, `PostToolUse` и `Stop` и всегда работает fail-open при сбое парсинга.)*

```bash
# Быстрая локальная проверка хуков из CLI
ngpowers agy-hooks --event SessionStart
echo '{"toolCall":{"name":"run_command","args":{"CommandLine":"rm -rf .ngpowers"}}}' | ngpowers agy-hooks --event PreToolUse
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
  mcp_tools_warn_count: 20
  static_agents_warn_count: 4
  service_spec_warn_bytes: 30720
  stale_memory_days: 30
  max_log_mb: 5.0
```

```bash
# 1. Полный аудит Turn-0 бюджета, bloat (worktrees/skills/артефакты), .agents/rules/*.md, битых file:/// ссылок (включая context_overlays), устаревшей памяти и неиспользуемых MCP-тулов
ngpowers context-audit --strict --json

# 2. Предпросмотр и безопасная очистка (пустые worktree, ротация больших логов)
ngpowers prune-context --dry-run --json
ngpowers prune-context --apply --json

# 3. Регулярная ротация .jsonl > 5.0 MB в .gz и очистка пустых директорий worktree
ngpowers hygiene --rotate-logs --prune-empty-worktrees --max-mb 5.0 --json
```

---

## Шаг 5. Самопроверка харнеса, кастомные evals и метрики `context_health`

Команда `ngpowers harness-selftest` (алиас `ngpowers harness-eval`) проверяет `8` встроенных контрактов харнеса (`turn0_doc_budget`, `turn0_skills_budget`, `context_audit_pass`, `mcp_compact_contract`, `hooks_session_start`, `hooks_pretool_deny_ngpowers_rm`, `hooks_pretool_allow_doc`, `hooks_stop_loop_safe`) и дополнительно прогоняет проектные сценарии из `.ngpowers/evals/*.yml`:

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

# Экспорт DORA + SDD + блока context_health (Turn-0 токены, режим и число MCP-тулов)
ngpowers metrics export --format html --output .ngpowers/reports/dora.html
```

---

## Итог для команды

* Стартовый контекст (Turn-0) остаётся стабильным и компактным даже при росте числа навыков и правил.
* Прямые правки кода мимо worktree и деструктивные команды останавливаются хуком до выполнения, а не постфактум на ревью.
* Размер инструкций, журналов `.jsonl` и работоспособность самого харнеса проверяются детерминированными командами в локальной работе и CI.
