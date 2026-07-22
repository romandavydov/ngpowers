---
name: ngpowers-git
description: Динамический воркфлоу Git, управление ветками и шаблонами коммитов на основе .ngpowers/config.json.
---

# Воркфлоу Git и динамическая политика коммитов

Данный стандарт определяет правила оформления коммитов Git, именования веток и пуша с учётом настроек конкретного проекта из `.ngpowers/config.json`.

---

## 1. Динамическое чтение конфигурации Git

Перед выполнением любых Git-операций прочитайте манифест `.ngpowers/config.json` (если он есть):
* **Основая ветка (`git.mainBranch`):** Узнайте целевую ветку для слияния (например, `master`, `main` или `develop`).
* **Формат именования веток (`git.branchPattern`):**
  * По умолчанию (Ticket-prefixed): `{issueKey}_{shortDescription}` (например, `CIA-123_auth_refactoring`).
  * Conventional/Feature-prefixed: `feature/{shortDescription}` или `fix/{shortDescription}`.
* **Формат коммитов (`git.commitPattern`):**
  * По умолчанию: `{issueKey}: Краткое описание на русском языке`.
  * Conventional Commits: `feat({scope}): Description in English`.

---

## 2. Шаблон сообщения коммита

Коммит оформляется в соответствии с `git.commitPattern` проекта.

- **Формат по умолчанию:**
  `TRACKER-ID: Краткое описание изменений на русском языке`
  *Пример:* `CIA-123: Добавлен компонент `html.UserPage` и валидация`

- **Финальный коммит Фазы 4 (Описание PR):**
  Финальный коммит должен содержать заголовок, пустую строку и оформленный Changelog / Verification:
  ```
  TRACKER-ID: Краткое описание изменений
  
  ### Changelog / Список изменений:
  - [Изменение 1]
  - [Изменение 2]
  
  ### Verification / Результаты проверки:
  - [Результат проверки, например: Пройдены Playwright тесты, статус: OK]
  ```

---

## 3. Процесс слияния и настройки

1. **Гейт локальной проверки**: Перед коммитом закоммиченный код проверяется пре-коммит хуком ([pre_commit_gate.py](file:///scripts/pre_commit_gate.py)).
2. **Настройка имени и email агента**:
   ```bash
   git config --local user.name "<Имя Агента>"
   git config --local user.email "<agent@domain.com>"
   ```