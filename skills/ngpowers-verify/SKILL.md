---
name: ngpowers-verify
description: >
  [Phase 4] Прогнать тесты, линтеры и аудит безопасности.
  Активировать при запросах: «проверь», «verify», «test», «lint», «security audit».
---

Скилл для верификации кода.

## Процесс

1. **Получи `artifact_dir`** из `state.db`:
   ```
   python3 <project_root>/.ngpowers/scripts/state_db.py      --db <project_root>/.ngpowers/state.db      get-artifact-dir --task <feature_id>
   ```
2. Запусти тесты (`make test`, `npm test` или аналоги)
3. Запусти линтер (`make lint`, `npm run lint` или аналоги)
4. Проверь безопасность:
   - Go: `gosec` или `ngpowers-go-security-scanner`
   - JS: `npm audit` или `ngpowers-js-security-scanner`
5. Проверь UI/UX соответствие (`ngpowers-ui-ux-brandbook-testing`)
6. **Сформируй `walkthrough.md`** — отчёт о результатах проверки
7. **Если все проверки пройдены — заархивируй**:
   - Вычисли дату: `<год>/<квартал>` (например, `2026/Q3`)
   - `mv <project_root>/<artifact_dir> <project_root>/docs/archive/<год>/<квартал>/<feature_id>_<short_description>/`
   - Обнови `artifact_dir` в `state.db`:
     ```
     python3 <project_root>/.ngpowers/scripts/state_db.py        --db <project_root>/.ngpowers/state.db        set-artifact-dir --task <feature_id> --dir docs/archive/<год>/<квартал>/...
     ```
   - `git add . && git commit` с сообщением о завершении задачи

## E2E

- Используй `ngpowers-playwright-e2e` для Playwright-тестов
- Используй `ngpowers-webapp-testing` для веб-тестирования

## Changelog

- Используй `ngpowers-changelog-generator` для генерации чейнджлога