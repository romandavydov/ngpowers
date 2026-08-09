---
name: ngpowers-verify
description: >
  [Phase 4] Прогнать тесты, линтеры, аудит безопасности и экспорт отчетов.
  Активировать при запросах: «проверь», «verify», «test», «lint», «security audit».
---

# Скилл итоговой верификации кода и QA (Phase 4: Verify)

Этот навык выполняет комплексное тестирование, CISO-аудит безопасности, формирование `walkthrough.md`, экспорт HTML-отчёта SDLC и автоматическую архивацию задачи.

---

## 1. Процесс верификации (Phase 4 Pipeline)

1. **Проверка предфаз (Prerequisites Check):**
   - Получи `artifact_dir` из базы данных состояний:
     ```bash
     python3 scripts/state_db.py get-artifact-dir --task <feature_id>
     ```
   - Убедись в наличии артефактов `purpose.md` (Фаза 0), `prd.md` (Фаза 1), `task.md` (Фаза 2) и реализации кода (Фаза 3).

2. **Регистрация перехода Фазы 4 в `state.db`:**
   ```bash
   python3 scripts/state_db.py update-phase --task <feature_id> --phase 4
   ```

3. **Комплексное тестирование и аудит:**
   - **TDD Контроль покрытия:** Запусти проверку покрытия тестами `python3 scripts/enforce_test_coverage.py` (*MCP: `ngpowers_enforce_test_coverage`*). Если <80%, допиши тесты.
   - **OWASP Сканирование безопасности:** Запусти сканер секретов и OWASP уязвимостей `python3 scripts/security_owasp_scan.py` (*MCP: `ngpowers_security_owasp_scan`*).
   - **Детекция архитектурного дрейфа:** Проверь актуальность спецификаций `python3 scripts/detect_spec_drift.py` (*MCP: `ngpowers_detect_spec_drift`*).
   - **Петля авто-исправления:** При ошибках сборки запусти `python3 scripts/self_heal_loop.py --cmd "<test_cmd>"` (*MCP: `ngpowers_self_heal_loop`*).
   - **UI/UX & E2E Тесты:** Выполни E2E-тесты в браузере через [ngpowers-playwright-e2e](file://../ngpowers-playwright-e2e/SKILL.md) и [ngpowers-ui-ux-brandbook-testing](file://../ngpowers-ui-ux-brandbook-testing/SKILL.md).

4. **Формирование артефакта `walkthrough.md`:**
   - Сформируй отчёт о результатах проверки `<project_root>/<artifact_dir>/walkthrough.md` на основе результатов тестов и ревью.

5. **Проверка качества и экспорт отчетов (Quality Gate):**
   - Выполни скрипт-валидатор Гейта Качества:
     ```bash
     python3 scripts/validate_verify.py --task <feature_id>
     ```
   - Убедись, что вердикт гейта равен **PASSED**.

6. **Автоматическая архивация фичи:**
   - Перенеси артефакты задачи в архив с автоматической обновой SQLite `state.db`:
     ```bash
     python3 scripts/archive_task.py --task <feature_id>
     ```
   - Выполни финальный коммит изменений с указанием версии в чейнджлоге (`ngpowers-changelog-generator`).

---

## 2. Инструменты верификации

- `python3 scripts/enforce_test_coverage.py` — контроль покрытия тестами.
- `python3 scripts/security_owasp_scan.py` — сканер OWASP уязвимостей и утечек секретов.
- `python3 scripts/detect_spec_drift.py` — контроль архитектурного дрейфа.
- `python3 scripts/self_heal_loop.py` — авто-исправление упавших тестов.
- `ngpowers-playwright-e2e` — для E2E веб-тестирования в браузерах.
- `ngpowers-changelog-generator` — для генерации итогового чейнджлога перед коммитом.
- `python3 scripts/state_db.py export-feature-report --task <feature_id>` — экспорт HTML-отчёта SDLC.