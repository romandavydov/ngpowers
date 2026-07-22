---
name: ngpowers-design
description: >
  [Phase 1] Спроектировать техническую архитектуру, API-контракты и prd.md.
  Активировать при запросах: «спроектируй», «design», «архитектура», «API spec».
---

Скилл для проектирования технической архитектуры.

## Процесс

1. Проанализируй `purpose.md` (если есть) или запрос пользователя
2. **Получи `artifact_dir`** из `state.db`:
   ```bash
   python3 scripts/state_db.py get-artifact-dir --task <feature_id>
   ```
   — вернёт путь вроде `docs/active/CIA-5433_get_policy_members/`
   — Если `artifact_dir` не найден — запроси `feature_id` у пользователя или вычисли по git-ветке
3. Сформируй `prd.md` с:
   - **Диаграмма архитектуры Mermaid C4 (Container Diagram):** Визуализация взаимодействия компонентов, клиентов, БД и внешних систем.
     ```mermaid
     graph TD
         Client[Web Client / Mobile] -->|REST / HTTP| API[API Gateway]
         API -->|gRPC| Svc[Catalog Service]
         Svc -->|SQL| DB[(PostgreSQL)]
         Svc -->|Events| Queue[NATS JetStream]
     ```
   - Техническая архитектура и границы сервисов
   - API-контракты (OpenAPI/Protobuf)
   - Модели данных и схемы БД
   - Описание resilience-паттернов (Circuit Breaker, Retries, Deadlines)
4. **Сохрани как `<project_root>/<artifact_dir>/prd.md`**

## Ресурсы

- Используй conventions из `service_spec.md` проекта
- Опирайся на существующую кодовую базу