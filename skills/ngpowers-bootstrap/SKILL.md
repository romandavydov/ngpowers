---
name: ngpowers-bootstrap
description: >
  Инициализировать NGPowers в проекте (сканирование, опрос, генерация config.json, CODESTYLE.md, service_spec.md и хуков).
  Активировать при запросах: «инициализируй проект», «bootstrap», «настрой ngpowers».
---

# Скилл инициализации NGPowers (Bootstrap)

Этот навык выполняет первичную инициализацию NGPowers в любом репозитории (одиночном сервисе, библиотеке, монорепозитории или воркспейсе).

---

## Процесс

1. Вызови навык [ngpowers-project-bootstrapper](file://../ngpowers-project-bootstrapper/SKILL.md) для автоматического сканирования стека и выявления типа архитектуры.
2. Проведи точечный опрос через [ngpowers-grill-me](file://../ngpowers-grill-me/SKILL.md) для снятия пропущенных невыявленных правил (GitFlow, именование веток, `CODESTYLE.md`).
3. Сформируй манифест `.ngpowers/config.json`.
4. Сгенерируй спецификации `service_spec.md` (глобальный индекс и/или локальные спецификации компонентов).
5. Создай `GIGACODE.md` в корне репозитория.
6. Установи пре-коммит хуки качества через `python3 scripts/setup_hooks.py`.