---
name: ngpowers-sdlc-analytics
description: >
  Генерация SDLC-аналитики, DORA-метрик, фокусных HTML-отчетов по фиче (sdlc_report_<task_id>.html) и экспорта Enterprise UI-дашборда (sdlc_dashboard.html).
  Активировать при запросах: «покажи аналитику», «sdlc analytics», «отчет по фиче», «покажи дашборд», «экспортируй отчёт», «статистика задач».
---

# Инструкция к навыку SDLC-Аналитики и Инжинирингового Дашборда (SDLC Analytics)

Этот навык координирует генерацию аналитических отчетов эффективности разработки, DORA-метрик, CISO-безопасности и экспорт отчетов из базы данных `.ngpowers/state.db`.

---

## 1. Двухуровневый формат экспорта отчётов

### А. Режим 1: Single-Feature Pipeline Report (`sdlc_report_<task_id>.html`)
Предназначен для проверки ОДНОЙ конкретной задачи на Фазе 4 (`ngpowers-verify`), в CI/CD или при прикреплении к Pull/Merge Request:

```bash
# Получить JSON-вердикт
python3 scripts/state_db.py report --task <feature_id>

# Сгенерировать фокусный HTML-отчёт по фиче:
python3 scripts/state_db.py export-feature-report --task <feature_id>
```

* **Результат:** Сохраняется в `<project_root>/.ngpowers/reports/sdlc_report_<feature_id>.html`.
* **Содержимое:** Карточка вердикта (`PASSED` / `BLOCKED`), CISO-безопасность (`open` / `mitigated`), QA-дефекты, таймлайн Handoffs и привязанные артефакты.

---

### Б. Режим 2: Enterprise UI Explorer Dashboard (`sdlc_dashboard.html`)
Предназначен для лидов и руководства для аудита ВСЕХ сотен задач проекта:

```bash
python3 scripts/state_db.py export-dashboard
```

* **Результат:** Сохраняется в `<project_root>/.ngpowers/reports/sdlc_dashboard.html`.
* **Содержимое:** Полный дашборд со 100% детальностью, мгновенным поиском по задачам, фильтрацией по фазам и статусам, рейтингом проблемных файлов (**Hotspot File Radar**) и модальным окном детализации задачи с 4 вкладками (Handoff Timeline, CISO Security, QA Defects, Artifacts).

---

## 2. Формат отчёта для пользователя

```markdown
### 🚀 Сводный отчёт SDLC-Аналитики NGPowers

* **Запрошенная фича**: `[CIA-1003]`
* **Статус гейта**: `[🔴 BLOCKED / 🟢 PASSED]`

📊 **Ссылки на сгенерированные HTML-отчёты**:
- **Фокусный отчёт по фиче**: [sdlc_report_CIA-1003.html](file://<project_root>/.ngpowers/reports/sdlc_report_CIA-1003.html)
- **Общий Enterprise Дашборд проекта**: [sdlc_dashboard.html](file://<project_root>/.ngpowers/reports/sdlc_dashboard.html)
```
