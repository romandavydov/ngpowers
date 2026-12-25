# Стандарт топологии спецификаций NGPowers (Specs Topology Standard)

> [!IMPORTANT]
> Данный документ определяет канонический стандарт хранения, именования и иерархии спецификаций в NGPowers для одиночных сервисов и мультисервисных монорепозиториев.
> Следование стандарту исключает разночтения между ИИ-агентами, разработчиками и CI/CD пайплайнами.

---

## 1. Иерархия спецификаций (Пирамида спецификаций)

Спецификации в NGPowers разделены на 4 четких уровня ответственности:

```text
Уровень 0: Workspace Master Index (service_spec.md в корне)
           └─ Архитектурная карта всех сервисов воркспейса, Mermaid-диаграмма связей.

Уровень 1: Service Overview (service_spec.md внутри сервиса)
           └─ Архитектурный обзор сервиса, схемы БД, FSM, реестр Capabilities.

Уровень 2: Capability Spec (specs/<capability>.spec.md)
           └─ Границы бизнес-возможности, Use Cases, Living BDD Baseline сценарии.

Уровень 3: Task Delta Spec (docs/active/<task_id>/<capability>.delta.md)
           └─ Директивы мутации базовой спеки (ADD/MOD/REM/DEP) для конкретной задачи (не запись в ченджлог).
```

---

## 2. Монорепозиторий / Мультисервисный проект

### 2.1. Рекомендуемый стандарт: Capability (рядом с кодом сервиса)
Спецификации возможностей хранятся в `<service>/specs/*.spec.md` рядом с кодом сервиса (`specs.topology: "capability"`). Для простых однофайловых сервисов без подкаталога `specs/` используйте `specs.topology: "co-located"` (один `<service>/service_spec.md` на сервис).

```text
<PROJECT_ROOT>/
├── service_spec.md                      # [Уровень 0] Мастер-индекс монорепозитория
├── services/
│   ├── identity-svc/
│   │   ├── service_spec.md              # [Уровень 1] Обзор сервиса identity-svc
│   │   └── specs/                       # [Уровень 2] Capabilities данного сервиса
│   │       ├── session_auth.spec.md     # SPEC-ID: SPEC-IDENTITY-SESSION
│   │       └── oauth_providers.spec.md  # SPEC-ID: SPEC-IDENTITY-OAUTH
│   │
│   └── billing-svc/
│       ├── service_spec.md              # [Уровень 1] Обзор сервиса billing-svc
│       └── specs/
│           ├── payments.spec.md         # SPEC-ID: SPEC-BILLING-PAYMENTS
│           └── subscriptions.spec.md    # SPEC-ID: SPEC-BILLING-SUBSCRIPTIONS
│
└── docs/
    └── active/
        └── TASK-105/
            └── session_auth.delta.md    # [Уровень 3] Дельта задачи
```

#### Правило связывания дельты:
В дельта-спецификации `docs/active/<task_id>/session_auth.delta.md` в YAML frontmatter ОБЯЗАТЕЛЬНО указывается путь к целевой спецификации:
```yaml
---
id: SPEC-IDENTITY-SESSION
service: identity-svc
capability: session-auth
version: 1.2.0
type: delta
target_spec: services/identity-svc/specs/session_auth.spec.md
---
```

---

### 2.2. Альтернативный стандарт: Centralized (Централизованный)
Используется, если документация ведется техническими писателями в обособленной папке или синхронизируется с отдельным Git-репозиторием.

```text
<PROJECT_ROOT>/
├── specs/
│   ├── service_spec.md                  # [Уровень 0] Мастер-индекс воркспейса
│   ├── identity-svc/
│   │   ├── service_spec.md              # [Уровень 1] Обзор identity-svc
│   │   ├── session_auth.spec.md         # [Уровень 2] Capability: session_auth
│   │   └── oauth_providers.spec.md      # [Уровень 2] Capability: oauth_providers
│   └── billing-svc/
│       ├── service_spec.md              # [Уровень 1] Обзор billing-svc
│       └── payments.spec.md             # [Уровень 2] Capability: payments
└── services/
    ├── identity-svc/                    # Только исходный код
    └── billing-svc/                     # Только исходный код
```

---

## 3. Одиночный сервис (Single-Service Repository)

Для репозиториев с одним сервисом, библиотекой или CLI-утилитой:

### 3.1. Для сервисов с несколькими возможностями (Рекомендуется):
```text
<PROJECT_ROOT>/
├── service_spec.md                      # [Уровень 1] Обзор сервиса и реестр возможностей
└── specs/                               # [Уровень 2] Спецификации функциональных модулей
    ├── core_engine.spec.md              # SPEC-ID: SPEC-CORE-ENGINE
    └── export_import.spec.md            # SPEC-ID: SPEC-CORE-EXPORT
```

### 3.2. Для простых микросервисов (Service Monolith):
Если сервис выполняет ровно одну функцию (до 5 ключевых файлов):
```text
<PROJECT_ROOT>/
└── service_spec.md                      # Единая спецификация (обзор + сценарии в секции 6)
```

---

## 4. Соглашение об идентификаторах (ID Conventions)

1. **Спецификации (`SPEC-ID`):**
   - Формат: `SPEC-<SERVICE_UPPER>-<CAPABILITY_UPPER>`
   - Примеры: `SPEC-IDENTITY-SESSION`, `SPEC-BILLING-PAYMENTS`, `SPEC-CORE-IMPORT`.
2. **Сценарии (`SCN-ID`):**
   - Формат: `SCN-<CAPABILITY_PREFIX>-<NUMBER>`
   - Примеры: `SCN-AUTH-001`, `SCN-PAY-002`, `SCN-EXPORT-003`.
3. **Версионирование (`Revision`):**
   - Используется SemVer: `1.0.0`, `1.1.0`. Инкрементируется при статусе `[MODIFIED]`.

---

## 5. Конфигурация в `.ngpowers/config.yml`

Топология декларируется в конфигурационном файле проекта:

```yaml
specs:
  topology: "capability"          # "capability" (specs/*.spec.md), "co-located" (service_spec.md) или "centralized" (specs/<service>/)
  strict_validation: true         # Требовать YAML frontmatter и обязательные разделы в validate-spec
  enforce_rfc2119_must: false     # Требовать ключевые слова RFC-2119 MUST/SHALL/SHOULD в сценариях

documentation:
  active_dir: "docs/active"       # Дельта-спеки задач (<TASK-ID>/<capability>.delta.md)
```
