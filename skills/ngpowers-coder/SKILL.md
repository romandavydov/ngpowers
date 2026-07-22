---
name: ngpowers-coder
description: >
  [Phase 3] Реализовать задачи из чек-листа task.md с соблюдением локального CODESTYLE.md и настроек .ngpowers/config.json.
  Активировать при запросах: «реализуй», «code», «implement», «напиши код».
---

# Скилл разработки кода (Phase 3: Coder)

Этот навык координирует реализацию задач из чек-листа `task.md` в изолированном воркспейсе Git Worktree с удержанием правил кодинга команды.

---

## 1. Процесс разработки

1. **Подгрузка правил проекта (Hot-Reload):**
   * Загрузите `.ngpowers/config.json` (если есть).
   * Если в `config.json` указан `codestyle.docFile` (например `CODESTYLE.md` или `CONVENTIONS.md`) — прочитайте его.
2. **Прочитайте `task.md`** по пути `docs/active/<feature_id>_<short_desc>/task.md`.
3. **Реализация задач:**
   * Напишите код в соответствии со стековыми скиллами (`ngpowers-go`, `ngpowers-frontend`, `ngpowers-sql`) и с учётом `CODESTYLE.md` проекта.
   * Отмечайте выполненные подпункты маркером `[x]` в `task.md`.
   * Напишите автотесты на новый функционал.
4. **Контроль лимитов (Circuit Breaker):**
   * Не делайте более 5 редактирований файла без успешного прогона компиляции/линтинга.

---

## 2. Оптимизация и инструменты

- `ngpowers-go-optimization` — для оптимизаций Go (память, `sync.Pool`, CPU).
- `ngpowers-bundle-optimizer` — для оптимизации фронтенд-бандлов.
- `ngpowers-pgo-performance` — для PGO-сборки Go.