---
name: ngpowers-verify
description: >
  [Phase 4] Прогнать тесты, линтеры и аудит безопасности.
  Активировать при запросах: «проверь», «verify», «test», «lint», «security audit».
---

Скилл для верификации кода.

## Процесс

1. Запусти тесты (`make test`, `npm test` или аналоги)
2. Запусти линтер (`make lint`, `npm run lint` или аналоги)
3. Проверь безопасность:
   - Go: `gosec` или `ngpowers-go-security-scanner`
   - JS: `npm audit` или `ngpowers-js-security-scanner`
4. Проверь UI/UX соответствие (`ngpowers-ui-ux-brandbook-testing`)
5. Сформируй отчёт

## E2E

- Используй `ngpowers-playwright-e2e` для Playwright-тестов
- Используй `ngpowers-webapp-testing` для веб-тестирования

## Changelog

- Используй `ngpowers-changelog-generator` для генерации чейнджлога