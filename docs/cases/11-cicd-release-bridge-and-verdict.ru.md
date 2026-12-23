[English](11-cicd-release-bridge-and-verdict.md) | [Русский](11-cicd-release-bridge-and-verdict.ru.md)

# Кейс 11: CI/CD Release Bridge (`ngpowers release`) и `ReleaseVerdict v1`

**Контекст:** команда поставляет сервисы (например `orders-api`, `web-ui`) через внешнюю CI/CD-систему и хочет, чтобы ИИ-агенты запускали промоуты, ждали завершения с **0 LLM-токенов**, получали выжимку ошибок `<= 2 KB` и безопасно откатывали релизы **без** доступа cluster-admin и локальных fallback-сборок `docker build`.

**Рабочая модель:** **Thin Agent, Fat Deterministic Pipeline** + **Build Once, Promote by Digest**. Неизменяемые артефакты (`sha256:...` OCI digest или пакеты с контрольной суммой) продвигаются на изолированных fast-lane раннерах CI, а `ngpowers release` обеспечивает оценку риска, одноразовые ACP `R2` HITL-токены, ожидание за 0 токенов, триаж логов CI и автоматическую запись в `state.db`.

**Поддерживаемые пресеты:** `pslc-supervised`, `pslc-autonomous`, `e2e-standard`, `e2e-strict` (CLI-first по умолчанию, `0` Turn-0 MCP-тулов; автоматически доступен при `mcp_mode: bridge`).

---

## Шаг 0. Установка NGPowers, per-env `runtime_mode` и ограниченные CI-токены

Установите NGPowers и задайте `runtime_mode` по окружениям и параметры CI-провайдера в `.ngpowers/config.yml`. Храните только **имя переменной среды** (`token_env`) — никогда сам токен:

```bash
ngpowers install --dir . --preset e2e-standard --env antigravity cursor --non-interactive
export GITLAB_TOKEN="your-scoped-token"
```

```yaml
pslc:
  runtime:
    mode: "kubernetes"
    deploy_target: "ci"
  ci:
    provider: "gitlab_ci" # github_actions | gitea_actions (gitea/forgejo/gitverse) | gitlab_ci | jenkins | bitbucket_pipelines | custom_cli
    base_url: "https://ci.example.com"
    project: "demo-org/orders-api"
    default_workflow: "job_name:promote-to-prod" # уберите или переопределите в "" для сервиса для запуска POST /pipeline
    default_ref: "main" # опциональный override; fallback на git.target_branch, затем "main"
    batch_mode: "per_service" # per_service | single_pipeline
    batch_service: "" # опциональный ключ оркестратора в pslc.ci.services
    services_var: "" # опциональный alias-переменной рядом с NGP_SERVICES (напр. "SERVICES")
    token_env: "GITLAB_TOKEN"
    poll_interval_sec: 10
    watch_timeout_sec: 900
  environments:
    local:
      runtime_mode: "docker_compose"
      max_autonomy: "R5"
      hitl_required: false
    stage:
      runtime_mode: "kubernetes"
      max_autonomy: "R4"
      hitl_required: false
    prod:
      runtime_mode: "kubernetes"
      max_autonomy: "R2"
      hitl_required: true
      require_rollback_plan: true
```

Проверьте готовность до первого релиза (`is_set` сообщает наличие переменной без вывода секрета; `--check-remote` также заполняет `remote_check.capabilities`, включая non-fatal предупреждение при недоступности Protected Environments API на GitLab CE/Free):

```bash
ngpowers release doctor --check-remote --json
```

---

## Шаг 1. Подключение zero-install CI-шаблона и `ReleaseVerdict v1`

Скопируйте подходящий шаблон из `templates/ci/` в репозиторий. Ни один шаблон не требует установки NGPowers внутри CI-контейнеров — каждый формирует `ReleaseVerdict v1` (`schema_version: "1.0"`) через артефакт `release-verdict.json` и/или однострочный маркер в логе `NGP_RELEASE_VERDICT_V1:{...}`:

| Провайдер (`pslc.ci.provider`) | Эталонный шаблон | Механизм запуска | Канал доставки вердикта |
| :--- | :--- | :--- | :--- |
| `github_actions` | `templates/ci/github-actions-pslc.yml` | `workflow_dispatch` | Zip-артефакт `release-verdict.json` + stdout-маркер |
| `gitea_actions` (`gitea`, `forgejo`, `gitverse`) | `templates/ci/gitea-gitverse-release.yml` | `workflow_dispatch` (`/api/v1`) | Stdout-маркер `NGP_RELEASE_VERDICT_V1` |
| `gitlab_ci` | `templates/ci/gitlab-ci-pslc.yml` | `POST /pipeline`, `job:<id>` или `job_name:<name>` | Артефакт `release-verdict.json` + trace-маркер |
| `jenkins` | `templates/ci/jenkins-release-verdict.Jenkinsfile` | `buildWithParameters` + CSRF crumb | Архивный `release-verdict.json` + console log |
| `bitbucket_pipelines` | `templates/ci/bitbucket-pipelines-release.yml` | Запуск custom pipeline | Step-log маркер `NGP_RELEASE_VERDICT_V1` |
| `custom_cli` (SourceCraft, Azure DevOps, корпоративный CI) | `templates/ci/custom-cli-sourcecraft-azure.yml` | `shell=False` argv + `NGP_*` env | Stdout JSON или `verdict_path` |

**Бюджеты контракта и batch-релизы:**
* `mode: "single"` ограничивает размер `<= 2 KB` (`services[]` из 1 элемента); `mode: "batch"` поддерживает релиз-поезда до `16 KB` с детерминированным статусом `partial_failure`, при этом сводка для LLM всегда сжимается до `<= 2 KB`.
* Для центральных GitOps/оркестратор-репозиториев задайте `batch_mode: single_pipeline` и `batch_service` (или передайте `--orchestrator <key> --services svc-a svc-b`), чтобы отправить **один** триггер CI с `NGP_SERVICES` (и опциональной alias-переменной `services_var`). Одновременное использование `--service` и `--services` отклоняется.
* Рекомендуется передавать полный 40-символьный `commit_sha` и `sha256:...` `artifact_digest` (при инжесте поддерживается prefix-match от 7 hex-символов).

---

## Шаг 2. Pre-Flight оценка риска и ACP `R2` HITL-гейт

Когда протестированный digest готов к выкату в `prod`, агент вызывает одну команду:

```bash
ngpowers release promote --service orders-api --env prod --digest sha256:0123456789abcdef --sha 0123456789abcdef0123456789abcdef01234567 --wait --json
```

До любого обращения к CI API NGPowers выполняет три детерминированные проверки:
1. **ACP Kill-Switch:** активный kill-switch возвращает `DENY` (exit `1`).
2. **6-факторная оценка риска:** исчерпанный SLO Error Budget включает `RELEASE_FREEZE` (exit `3`; промоут фич заблокирован, но откаты разрешены).
3. **HITL-тормоз для `prod` (`R2`):** возвращает `WAITING_HITL` (exit `2`) с одноразовым TTL-токеном `HITL-*`, привязанным к `(action=deploy, service=orders-api, env=prod, digest=sha256:...)`.

Человек проверяет риск и подтверждает токен:

```bash
ngpowers acp approve --token HITL-A1B2C3 --approver release-lead --json
```

**Граница доверия безопасности:** локальный `HITL-*` работает как pre-flight тормоз и корреляционный ID аудита (`NGP_APPROVAL_ID`). Авторитативной защитой `prod` остаются нативные механизмы CI (Protected Environments, обязательные ревьюеры, ручной approve). Для Free-tier / self-hosted CI без Protected Environments (например GitLab CE с `404` на `/protected_environments`) применяйте **4-уровневую схему доверия**: защищённая основная ветка, изолированный `ref_protected` fast-lane раннер, fail-closed список `ALLOWED_PROD_APPROVERS` с проверкой по аутентифицированному сервером актору (при запрете переопределения переменных триггера) и корреляция ACP `HITL-*`.

---

## Шаг 3. Запуск CI и блокирующее ожидание за 0 LLM-токенов

Агент повторяет команду с `--hitl-token` и `--wait`:

```bash
ngpowers release promote --service orders-api --env prod --digest sha256:0123456789abcdef --sha 0123456789abcdef0123456789abcdef01234567 --hitl-token HITL-A1B2C3 --wait --json
```

Что происходит внутри:
1. `verify_hitl_token()` сверяет scope, действие, привязку к digest/SHA и TTL с `consume=False`, а атомарно гасит токен (`token_consumed_at`) только после того, как `provider.trigger_*()` вернёт валидный run reference — ошибки pre-flight не сжигают подтверждение.
2. В GitLab при `default_workflow: "job_name:promote-to-prod"` адаптер находит пайплайн по `--sha`, выбирает manual-джобу по имени и вызывает `POST /jobs/{id}/play` с `NGP_APPROVAL_ID`, `NGP_RISK_SCORE` и `NGP_ARTIFACT_DIGEST`.
3. Локальный Python-процесс опрашивает статус с экспоненциальным backoff (`10s -> 15s -> 22.5s -> ... -> 60s`) в пределах `watch_timeout_sec`. **Во время ожидания LLM не вызывается (`0` токенов).**

---

## Шаг 4. Авто-инжест вердикта, триаж логов `<= 2 KB` и синхронизация DORA / `EventDoctor`

По завершении пайплайна `ngpowers release watch` сам обрабатывает результат и будит агента **ровно один раз** с компактным JSON `<= 2 KB`:

* **Получение вердикта и честная ROI-телеметрия:** сначала читается `release-verdict.json` из артефактов CI, при отсутствии — маркер `NGP_RELEASE_VERDICT_V1` из логов джобы. Каждый спан `release.watch` и JSON-ответ фиксируют точный `verdict_source` (`artifact | log_marker | synthesized`), `verdict_tokens_estimated`, `summary_tokens_estimated` и `polls_offloaded`. На артефактном пути опциональный fail-soft `HEAD`-запрос (`Content-Length` в GitLab/Bitbucket/Gitea или `X-Text-Size` в Jenkins; отключён для сжатых zip-архивов GitHub Actions) считает `raw_tokens_estimated` и `tokens_saved` без скачивания raw-лога. Если `HEAD` возвращает `HTTP 200` с отсутствующим или нулевым `Content-Length`, GitLab сначала проверяет размер `trace`-артефакта в метаданных джобы (`job_metadata`), а GitLab/Bitbucket/Gitea используют 1-байтовый запрос `Range: bytes=0-0` (`range_probe`).
* **Триаж логов при сбое:** берётся только хвост (`256 KB` / `500` строк), вырезаются CI-секреты (`glpat-*`, `github_pat_*`, `ATBB*`, `PRIVATE-TOKEN`, `Bearer`, `Basic`) и prompt-injection шаблоны; отредактированный хвост сохраняется в `.ngpowers/logs/release-<run_id>.log`, агенту возвращаются **до 3 корневых ошибок** (`<= 200` символов каждая), а экономия `tokens_saved` пишется в `.ngpowers/telemetry.jsonl`.
* **Синхронизация `state.db`:** каждая запись `services[]` идемпотентно сохраняется в `deployments` (по `idempotency_key`), при `succeeded` обновляется `tasks.deployed_at` для DORA Lead Time, `EventDoctor` получает `commit_sha` и время завершения для `post_deploy_grace_minutes`, а в хэш-цепь `.ngpowers/audit.jsonl` пишется `release_verdict_ingested`.

Отдельная проверка статуса или оффлайн-инжест файла вердикта:

```bash
ngpowers release status --service orders-api --env prod --run job:602 --json
ngpowers release ingest --file release-verdict.json --json
```

---

## Шаг 5. Детерминированный откат, Kill-Switch и проверка аудита

Откат остаётся разрешённым даже при `RELEASE_FREEZE` и идёт через тот же ограниченный ACP + CI контур (ветка разрешается строго как `--ref` -> `pslc.ci.services.<svc>.default_ref` -> `pslc.ci.default_ref` -> `git.target_branch` -> `"main"` без сканирования локальных поддиректорий):

```bash
ngpowers release rollback --service orders-api --env prod --to sha256:fedcba9876543210 --ref master --hitl-token HITL-RB1234 --wait --json
```

Экстренная остановка, проверка целостности аудит-цепи и экспорт DORA-метрик:

```bash
ngpowers acp revoke --scope all --reason "Emergency prod freeze" --json
ngpowers policy verify-audit --json
ngpowers metrics export --json
```
