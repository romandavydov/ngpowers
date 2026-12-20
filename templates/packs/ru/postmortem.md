---
incident_id: "{incident_id}"
service_id: "{service_id}"
severity: "{severity}"
env: "{env}"
commander: "{commander}"
status: "{status}"
created_at: "{created_at}"
mitigated_at: "{mitigated_at}"
approved_by: "{approved_by}"
---

# Безобвинительный постмортем: {incident_id} — {title}

> **Принцип:** Разбираем системные причины, защитные барьеры и пробелы в обратной связи — без поиска виноватых.

## 1. Краткая сводка и влияние
- **Сервис:** `{service_id}` (`{env}`)
- **Критичность:** `{severity}`
- **Влияние на пользователей / бизнес:** {impact_summary}
- **Подозрительный релиз / ChangePassport:** `{suspected_passport_id}`
- **Runbook устранения:** `{mitigation_runbook_id}`

## 2. Хронология (UTC)
{timeline_markdown}

## 3. Анализ корневой причины (5 Why)
- **Корневая причина:** {root_cause}
- **Наблюдаемые сигнатуры ошибок:**
{signatures_markdown}
- **Затронутые файлы / компоненты:**
{affected_files_markdown}

## 4. Сопутствующие факторы
- **Обнаружение:** Как зафиксировали сбой и почему это заняло столько времени?
- **Локализация:** Что ускорило или замедлило восстановление?
- **Предотвращение:** Какая pre-deploy проверка, пункт ORR или тест отсутствовали?

## 5. План действий и обратная связь в PDLC
- [ ] Зафиксировать регрессионный сценарий `SCN-OPS-{incident_id}` в живой BDD-спецификации (`ngpowers bridge emit-feedback`).
- [ ] Добавить автотест, воспроизводящий точную причину сбоя.
- [ ] Обновить или повысить статус Runbook и документации в Knowledge Mesh.
