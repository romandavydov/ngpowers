---
name: ngpowers-design
description: >
  [Phase 1] Спроектировать техническую архитектуру, API-контракты и prd.md.
  Активировать при запросах: «спроектируй», «design», «архитектура», «API spec».
---

Скилл для проектирования технической архитектуры, моделей данных, FSM и API-контрактов.

## Процесс работы (Phase 1 Pipeline)

1. **Проверка зависимости Фазы 0 (Prerequisite Check):**
   - Получи `artifact_dir` из базы данных состояний:
     ```bash
     ngpowers state get-artifact-dir --task <feature_id>
     ```
   - Проверь наличие и полноту `purpose.md` в `<project_root>/<artifact_dir>/purpose.md`.
   - Если `purpose.md` отсутствует — запусти навык [ngpowers-purpose](file:///.ngpowers/skills/ngpowers-purpose/SKILL.md) для выполнения Фазы 0.

2. **Регистрация перехода Фазы 1 в `state.db`:**
   ```bash
   ngpowers state update-phase --task <feature_id> --phase 1
   ```

3. **Интеграция CISO и Аудит Архитектуры:**
   - Для построения модели угроз безопасности ориентируйся на принципы из [ngpowers-security-ciso](file:///.ngpowers/skills/ngpowers-security-ciso/SKILL.md).
   - Для проектирования отказоустойчивости (Circuit Breaker, Retries, Rate Limiting) опирайся на [ngpowers-architecture-resilience-audit](file:///.ngpowers/skills/ngpowers-architecture-resilience-audit/SKILL.md).

4. **Формирование `prd.md` (Принцип Zero Spec Drift):**
   - Используй шаблон [templates/prd.md](file:///.ngpowers/templates/prd.md).
   - **СТРОГИЙ ЗАПРЕТ:** Не копируй в PRD дубликаты исходного кода, DDL или Protobuf-схем.
   - Обязательно указывай **Ground Truth Markdown-ссылки** вида `[Файл](file:///path/to/file)` на реально существующие файлы кодовой базы.
   - Сформируй валидную визуальную диаграмму топологии **Mermaid C4 (Container Diagram)**:
     ```mermaid
     graph TD
         Client[Web Client / Mobile] -->|REST / HTTP| API[API Gateway]
         API -->|gRPC| Svc[Catalog Service]
         Svc -->|SQL| DB[(PostgreSQL)]
         Svc -->|Events| Queue[NATS JetStream]
     ```
   - Пропиши схемы API, таблицы/индексы БД, Конечный автомат (FSM), Модель угроз и QA-инварианты.
   - Сохрани документ как `<project_root>/<artifact_dir>/prd.md`.

5. **Проверка качества (Quality Gate):**
   - Выполни скрипт-валидатор для подтверждения корректности PRD-документа и всех Ground Truth ссылок:
     ```bash
     ngpowers validate-prd --file <artifact_dir>/prd.md
     ```
   - Если валидатор вернул ошибку или нашел битые ссылки, исправь замечания до завершения фазы.

---

## Ресурсы

- Шаблон: [templates/prd.md](file:///.ngpowers/templates/prd.md)
- Используй conventions из `service_spec.md` и существующую кодовую базу как единственные источники правды (Ground Truth).