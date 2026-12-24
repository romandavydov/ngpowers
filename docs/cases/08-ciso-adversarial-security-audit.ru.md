[English](08-ciso-adversarial-security-audit.md) | [Русский](08-ciso-adversarial-security-audit.ru.md)

# Кейс 8 (Adversarial CISO: Maximum Security by Default): Adversarial 6-Phase Security Audit, Zero Theater и мост в Product Owner

**Контекст команды:** продуктовая или платформенная команда, для которой критически важно выпускать приложения без скрытых уязвимостей (IDOR/BOLA, обходы authZ, многошаговый SSRF/SQLi, race conditions/TOCTOU, утечки секретов, MCP Tool Poisoning) и не полагаться на формальные «зелёные» regex-отчёты.

**Принцип Maximum-by-Default Security:** строгость безопасности (`security.strictness: maximum`, `ASVS 5.0 L3`) включена **по умолчанию во всех пресетах** (даже в `pdlc-lite`) ортогонально `pdlc_depth`. При `security.risk_adaptive: true` выбирается полный `maximum` (ASVS L3 6 фаз) на высокорисковых диффах (`high_risk_path_patterns`: auth/iam/crypto/sql/k8s/trading/удалённые проверки) и облегчённый проход `balanced`/`minimal` на правках UI/документации. Скилл `ngpowers-security-ciso` монтируется везде, diff-first гейты (`validate-verify`, `test-honesty`) проверяют прежде всего изменённые файлы, а любое понижение строгости фиксируется в `.ngpowers/audit.jsonl`.

---

## Шаг 1. Проверка готовности среды и миграция конфига после обновления фреймворка

```bash
# Глобальный доктор: проверяет конфиг (config_schema_sync), сканеры безопасности, PO и AI-PSLC
ngpowers doctor --json

# Если после обновления фреймворка в .ngpowers/config.yml не хватает новых секций (security/observability/product):
ngpowers doctor --fix --json

# Инвентаризация установленных vs недостающих бинарей безопасности под стек репозитория:
ngpowers triage-security check-tools --json
```

---

## Шаг 2. Tier 0: Честный мульти-сканер (`Zero Theater`)

```bash
# Запускает owasp-scan (Pre-Filter) + ВСЕ применимые сканеры (semgrep, gitleaks, osv-scanner, trivy + стековые)
ngpowers triage-security auto --json
```

* `exit 0` (`VERIFIED_PREFILTER_CLEAN`): все применимые сканеры реально отработали без находок, но `semantic_audit_required: true` всё равно требует семантического аудита.
* `exit 1` (`VULNERABILITIES_FOUND`): найдены уязвимости.
* `exit 2` (`INCOMPLETE_COVERAGE`): часть применимых сканеров не установлена (`missing_scanners` с командами установки и списком слепых зон). В режиме `maximum` это **блокирует гейт** (никаких тихих `exit 0`).
* `owasp-scan` вычисляет исключения и игнорируемые директории относительно корня сканируемой области (проверяя код внутри `.ngpowers/workspaces/*` worktree), распознаёт Rust `tests.rs` / `*_test.rs` и безопасно маскирует встроенные `#[cfg(test)]` блоки.
* Дополнительные флаги и проверки версий: `--semgrep-config <path>`, `--offline` (fail-closed для `semgrep --config auto`, проброс `--offline` в `osv-scanner`), отдельный скан истории `ngpowers triage-security gitleaks-git --json` и предупреждения `scanner_warnings` (`trivy` `CVE-2026-33634`, `gitleaks` `CVE-2026-63728`).

---

## Шаг 3. Phase 1: Карта поверхности атаки, регрессии в `git diff` и `coverage_ledger.json`

```bash
# По PR-диффу (или --full для полного аудита всего репозитория)
ngpowers security-surface --output-dir .ngpowers/security --json
```

Генерируются:
* `.ngpowers/security/attack_surface.json`: все entrypoints/роуты, auth-границы, SQL/HTTP/exec/FS/AI sinks и **`removed_security_controls`** (удалённые проверки `auth`, `tenant_id`, `if err != nil`, `timeout` в `git diff`).
* `.ngpowers/security/coverage_ledger.json`: реестр всех `high_risk` и `medium_risk` юнитов, которые агент `ngpowers-security` **обязан** закрыть на 100%.

---

## Шаг 4. Phase 2–5: 4 Adversarial Hunters -> Skeptic FP-Check -> Variant Analysis -> `[SCN-SEC-*]`

Агент [`ngpowers-security`](../../agents/ngpowers-security.md) (по [`ngpowers-security-ciso/SKILL.md`](../../skills/ngpowers-security-ciso/SKILL.md) и 3 плейбукам в `references/`):
1. Проходит все юниты `coverage_ledger.json` через 4 угла атаки (параллельными субагентами или 4 линзами в `solo`):
   * `hunter_a_authz_idor`: матрица `Endpoint x Actor x Owner x SQL WHERE`, BOLA/IDOR, BFLA, JWT/DPoP;
   * `hunter_b_taint_injection`: многошаговый `Source -> Transform -> Sink` (SQLi, SSRF с post-DNS IP check, Path Traversal `os.OpenRoot`, Cmdi, XSS);
   * `hunter_c_business_logic_race`: TOCTOU/double-spend, обход FSM, fail-open `A10:2025`;
   * `hunter_d_supply_iac_ai`: CI/CD poisoning, K8s/Docker, TLS 1.3/PQC, Prompt Injection, MCP Tool Poisoning, AWI.
2. Свежий **Adversarial Skeptic (`FP-Check`)** пытается опровергнуть каждого кандидата, присваивая `confirmed` (с полным `attack_path`), `needs_validation` или `rejected`.
3. По каждой `confirmed` дыре проводится **Variant Analysis** по всей кодовой базе (`variant_search_done: true`), а для `CRITICAL`/`HIGH` добавляется негативный security-тест `[SCN-SEC-*]`.

---

## Шаг 5. Phase 6: Anti-Rubber-Stamp Гейт и автопроброс в Product Owner Backlog

```bash
ngpowers validate-security-audit \
  --report .ngpowers/security/security_audit.json \
  --ledger .ngpowers/security/coverage_ledger.json \
  --task TASK-201 --strict --json
```

* **Анти-отписочная защита:** гейт **блокирует** отчёт, если пропущен хотя бы один `high_risk`/`medium_risk` юнит, если в `checked_controls` написано формальное `"ok / looks fine"`, если не выполнены все 4 Hunter-линзы или отсутствует `attack_path` / `skeptic_verdict: "confirmed"` / `variant_search_done` / `negative_test_ref` (для блокирующих `CRITICAL`/`HIGH` при `require_negative_security_tests: true`); временное принятие риска `POL-SEC-001` оформляется через `ngpowers policy resolve --policy POL-SEC-001 --fork risk_acceptance`.
* **`CRITICAL`/`HIGH`:** пишутся в `state.db -> vulnerabilities` и блокируют merge через `POL-SEC-001`.
* **`MEDIUM`/`LOW`, `needs_validation` и `missing_scanners`:** автоматически попадают в `state.db -> product_signals` (`source_type: ciso_audit`, `category: quality`) и учитываются в бэклоге Product Owner (`ngpowers backlog prioritize`).
