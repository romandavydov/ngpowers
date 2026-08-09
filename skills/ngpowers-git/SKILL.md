---
name: ngpowers-git
description: Динамический воркфлоу Git, управление ветками и шаблонами коммитов на основе .ngpowers/config.yml.
---

# Воркфлоу Git и динамическая политика коммитов

Данный стандарт определяет правила оформления коммитов Git, именования веток и пуша с учётом настроек конкретного проекта из `.ngpowers/config.yml`.

---

## 1. Динамическое чтение конфигурации Git

Перед выполнением любых Git-операций прочитайте манифест `.ngpowers/config.yml` (если он есть):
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

## 3. Срочные аварийные заплаты и Fast Track

1. **Аварийные заплаты (Hotfix Protocol):**
   * При устранении критических сбоев запускай конфигурируемый аварийный заплат:
     ```bash
     python3 scripts/hotfix_gate.py --desc "<bug_desc>" --root-cause "<cause>" --resolution "<fix>"
     ```
     *(или MCP: `ngpowers_hotfix`)*.
   * Скрипт подтянет стратегию ветвления и целевую ветку из `config.yml` и сгенерирует постмортем-отчет.

2. **Микро-правки (Fast Track Protocol):**
   * Для 1-строчных правок вызывай атомарный протокол:
     ```bash
     python3 scripts/fast_track_change.py --desc "<description>" --file <file>
     ```

---

## 4. Процесс слияния и интеграции (Интеграция веток)

1. **Гейт локальной проверки**: Перед коммитом закоммиченный код проверяется пре-коммит хуком ([pre_commit_gate.py](file:///scripts/pre_commit_gate.py)).
2. **Интеграция веток по конфигурации `config.yml`:**
   * Прочитайте целевую ветку `target_branch` (например, `main`, `develop`, `master`) и стратегию ветвления из `.ngpowers/config.yml`.
   * **Режим с Pull Request / Merge Request (`tracker_based`, `github_flow`, `gitflow`):** Отправьте фича-ветку в удаленный репозиторий и создайте PR/MR в `target_branch`:
     ```bash
     git push origin <feature_branch>
     # Создать PR/MR в целевую ветку <target_branch>
     ```
   * **Режим без MR (`single_branch` или прямое слияние):** Если в проекте явно настроена стратегия `single_branch` или вы работаете без PR/MR:
     ```bash
     git checkout <target_branch>
     git merge <feature_branch>
     git branch -d <feature_branch>
     git push origin <target_branch>
     ```
3. **Настройка имени и email агента**:
   ```bash
   git config --local user.name "<Имя Агента>"
   git config --local user.email "<agent@domain.com>"
   ```