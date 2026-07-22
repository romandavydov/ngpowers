---
name: ngpowers-verify
description: >
  [Phase 4] Прогнать тесты, линтеры и аудит безопасности.
  Активировать при запросах: «проверь», «verify», «test», «lint», «security audit».
---

Скилл для верификации кода.

## Процесс

1. **Получи `artifact_dir`** из `state.db`:
   ```bash
   python3 scripts/state_db.py get-artifact-dir --task <feature_id>
   ```
2. Запусти тесты (`make test`, `npm test` или аналоги)
3. Запусти линтер (`make lint`, `npm run lint` или аналоги)
4. Проверь безопасность:
   - Вызови стратегический аудит `ngpowers-security-ciso`
   - Go: `gosec` или `ngpowers-go-security-scanner`
   - JS: `npm audit` или `ngpowers-js-security-scanner`
5. Проведи комплексное ревью изменений через **`ngpowers-code-review`** (Best Practices, CISO, Resilience, QA)
6. Проверь UI/UX соответствие (`ngpowers-ui-ux-brandbook-testing`)
7. **Сформируй `walkthrough.md`** — отчёт о результатах проверки на основе результатов `ngpowers-code-review` и тестов
8. **Если все проверки пройдены — заархивируй**:
   - Вычисли дату: `<год>/<квартал>` (например, `2026/Q3`)
   - `mv <project_root>/<artifact_dir> <project_root>/docs/archive/<год>/<квартал>/<feature_id>_<short_description>/`
   - Обнови `artifact_dir` в `state.db`:
     ```bash
     python3 scripts/state_db.py set-artifact-dir --task <feature_id> --dir docs/archive/<год>/<квартал>/...
     ```
   - `git add . && git commit` с сообщением о завершении задачи

## E2E

- Используй `ngpowers-playwright-e2e` для Playwright-тестов
- Используй `ngpowers-webapp-testing` для веб-тестирования

## Changelog

- Используй `ngpowers-changelog-generator` для генерации чейнджлога