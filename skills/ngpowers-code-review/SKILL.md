---
name: ngpowers-code-review
description: >
  Комплексный аудит и ревью кода (Code Review) по Git Diff или Pull Request.
  Активировать при запросах: «проведи ревью диффа», «code review», «проверь PR», «проведи аудит кода», «сделай ревью».
---

# Инструкция к комплексному ревью кода (Comprehensive Code Review)

Этот навык определяет порядок проведения независимого комплексного ревью кода по `git diff`, измененным файлам или Pull/Merge Request.

---

## 1. Процесс проведения ревью

1. **Автоматический запуск ревью (1-Click Automation):**
   - Для автоматического аудита `git diff` и записи найдов в `state.db` выполните:
     ```bash
     ngpowers code-review --diff-target main...HEAD --task <feature_id>
     ```
2. **Проведение аудита по 4 ключевым направлениям:**
   * **А. Качество кода и лучшие практики (Code Quality & Best Practices):**
     * Соблюдение SOLID, KISS, DRY.
     * Отсутствие маскировки ошибок (проглатывания exceptions, silent try/catch, закомментированных тестов).
     * Соблюдение конвенций языка (Go: `ngpowers-go`, TS/Next.js: `ngpowers-frontend`, SQL: `ngpowers-sql`).
   * **Б. Аудит безопасности CISO (CISO Security Audit):**
     * Вызов правил [ngpowers-security-ciso](file:///.ngpowers/skills/ngpowers-security-ciso/SKILL.md).
     * Отсутствие жестко закодированных секретов, токенов, ключей.
     * Защита от SQLi, LDAP-инъекций (LDAPi) и XSS.
     * Отсутствие флагов отключения TLS-валидации (например `InsecureSkipVerify: true`).
     * Защита PII-данных и соблюдение правил авторизации (RBAC).
   * **В. Надежность и производительность (Resilience & Performance):**
     * Вызов правил [ngpowers-architecture-resilience-audit](file:///.ngpowers/skills/ngpowers-architecture-resilience-audit/SKILL.md).
     * Передача и обработка `context.Context`, наличие явных таймаутов на сетевые вызовы и БД.
     * Отсутствие потенциальных утечек памяти или ресурсов (Graceful Shutdown).
   * **Г. Покрытие тестами (QA Coverage):**
     * Проверка наличия unit/integration тестов для измененной логики.
     * Запрет на пропуск тестов (`t.Skip()`, `describe.skip`).

3. **Формирование итогового отчета Code Review Report.**

---

## 2. Шаблон отчета Code Review Report

```markdown
# Отчёт об аудите кода (Code Review Report)

* **Источник изменений:** [Ветка / Git Diff / PR]
* **Статус проверки:** [🟢 APPROVED / 🔴 CHANGES_REQUESTED]

---

### 🚨 Блокирующие замечания (Critical & Security Issues)
* *[Указать уязвимости CISO, SQLi/LDAPi, утечки секретов или критические баги. Если нет — написать «Отсутствуют»]*

### ⚠️ Рекомендации по улучшению (Warnings & Code Style)
* *[Указать замечания по SOLID/KISS, читаемости, отсутствию таймаутов]*

### 💡 Положительные моменты (Highlights)
* *[Отметить хорошо написанный код или качественные тесты]*

---

### 🏁 Итоговый вердикт:
- **[ ] 🟢 APPROVED** — Код готов к слиянию.
- **[ ] 🔴 CHANGES_REQUESTED** — Требуется устранить блокирующие замечания перед коммитом.
```
