# 👑 Master Epic Decomposition: [Название Эпика / Инициативы] ([EPIC-ID])

> [!IMPORTANT]
> **Единый Мастер-Документ Эпика (2-Tier DRY PSDD Standard):**
> Этот документ объединяет 5 ролевых перспектив (Product Owner, Business Analyst, Systems Analyst / Architect, Backend & Frontend Lead, Team Lead) в единый источник правды.
> Заменяет разрозненные файлы `{proposal, prd, architecture, tasks}.md` на уровне эпика, исключая рассинхронизацию контекста (Spec Drift).

---

## 🎯 1. Продуктовый и Бизнес-Контекст (PO & BA Lens)

* **Идентификатор Эпика:** `[EPIC-ID]`
* **Проблема и Бизнес-цель:** [Какую боль пользователя или узкое место бизнеса решает этот эпик? Каков измеримый результат?]
* **Целевая аудитория / Акторы:** [Роли пользователей или внешние системы]
* **Метрики успеха и Business DoD:**
  - [Критерий 1: Что должно работать с точки зрения бизнеса и продукта, чтобы эпик считался успешно сданным?]
  - [Критерий 2: Целевые показатели SLA / Latency / Конверсии]
* **Дерево исходных источников (Knowledge Base Tree):**
  - 🏠 **[Корневое ТЗ / Документ]** (`[URL или file:/// путь]`)
    - 📄 **[Вложенная спецификация / Схема]** (`[URL или file:/// путь]`)

### 🚫 1.1. Явные продуктовые ограничения (Non-Goals / Out-of-Scope — YAGNI Guard)
* **Что КАТЕГОРИЧЕСКИ НЕ входит в рамки эпика:**
  - ❌ [Исключенная функция 1 — почему отложена или не нужна]
  - ❌ [Запрет на изменение смежных доменов / легаси-модулей]

---

## 🔄 2. Пользовательские сценарии, FSM и Краевые случаи (BA Lens)

### 2.1. Ключевые пользовательские / системные сценарии
* **Сценарий 1 (Happy Path):** Как `[роль]`, я хочу `[действие]`, чтобы `[ценность]`.
* **Сценарий 2:** Как `[роль]`, я хочу `[действие]`, чтобы `[ценность]`.

### 2.2. Жизненный цикл и Конечный автомат состояний (FSM)
> *Если сущности меняют состояния, опишите переходы и запрещенные состояния. Если не применимо — укажите `Stateless / N/A`.*
* **Состояния:** `CREATED` $\rightarrow$ `PROCESSING` $\rightarrow$ `COMPLETED` / `FAILED`
* **Запрещенные переходы:** Нельзя перейти из `COMPLETED` в `FAILED` или повторно оплатить `COMPLETED` заказ.

### 2.3. Матрица бизнес-инвариантов и Краевых случаев (Edge Cases Radar)
| № | Кейс / Условие (Edge Case) | Ожидаемое поведение системы (Инвариант) | Слой ответственности |
| :- | :--- | :--- | :--- |
| 1 | Повторный запрос (Double-click / Retry) | Идемпотентная обработка по `Idempotency-Key` или уникальному индексу, возврат `200 OK` / `409 Conflict` без дубля | Backend + DB |
| 2 | Конкурентное обновление одной записи | Оптимистичная блокировка (`version`) или `SELECT ... FOR UPDATE` | Backend / Repo |
| 3 | Пустой результат выборки / Ошибка сети | Корректный `Empty State` / `Error State` с кнопкой повтора без падения страницы | Frontend UI |

---

## 🏗️ 3. Системная Архитектура и Gap Analysis (SA, Architect & Back/Front Lens)

### 3.1. Аудит кодовой базы (Gap Analysis: As-Is vs To-Be)
* **🟢 Уже реализовано в репозитории (As-Is Ground Truth — переиспользуем):**
  - **[internal/domain/user.go](file:///internal/domain/user.go)** — Базовая доменная сущность и типы ролей.
  - **[src/shared/api/client.ts](file:///src/shared/api/client.ts)** — Настроенный HTTP-клиент с перехватчиками авторизации.
* **🟡 Требует модификации (`[MODIFIED]`):**
  - **[internal/handlers/http/routes.go](file:///internal/handlers/http/routes.go)** — Регистрация новых маршрутов.
* **🔵 Требует создания с нуля (`[ADDED]`):**
  - **[db/migrations/00X_feature.sql](file:///db/migrations/)** — Миграция таблиц и индексов БД.
  - **[internal/usecase/feature/](file:///internal/usecase/)** — Пакет бизнес-логики новой функциональности.
  - **[src/features/feature-name/](file:///src/features/)** — UI-фича, хуки состояния и формы.

### 3.2. Архитектурная схема взаимодействия (Mermaid Topology / Sequence)
```mermaid
flowchart LR
    UI["Frontend UI (Next.js / FSD)"] -->|REST / JSON| API["HTTP Handler Layer"]
    API --> UC["UseCase / Service Layer"]
    UC -->|SQL Tx| DB[("PostgreSQL")]
    UC -->|Publish Event| MQ["Message Bus / Events"]
```

### 3.3. Сводные контракты данных и Нефункциональные требования (NFR)
* **Изменения БД и Индексы:** [Краткая схема новых таблиц/колонок, обязательные индексы под `WHERE/ORDER BY`, стратегия миграции без даунтайма]
* **Сводный реестр API / Событий:**
  - `POST /api/v1/...` — [Назначение, основные коды ответа]
  - `GET /api/v1/...` — [Назначение, пагинация/фильтры]
* **Безопасность (AuthN/AuthZ) и Конфигурация:** [Проверка прав доступа, защита от IDOR, лимиты Rate Limit, новые переменные окружения в `config.go` / `.env`]

---

## 🗺️ 4. План-Граф Декомпозиции и PR-Срезов (Team Lead Lens)

> [!TIP]
> **Принцип нарезки:**
> * **Wave 0 (Foundation):** Единый стартовый PR с контрактами, кодогенерацией, миграциями БД и базовыми типами (развязывает руки всем последующим задачам).
> * **Wave 1..N (Vertical Slices):** Независимые вертикальные PR-инкременты (150–500 строк кода). Простые связанные чтения/операции сгруппированы вместе; сложные сценарии и UI вынесены в отдельные параллельные срезы.
> * **Worktree Isolation:** Задачи внутри одной параллельной волны НЕ модифицируют одни и те же файлы бизнес-логики.

### 4.1. Граф зависимостей выполнения (Mermaid Execution DAG)
```mermaid
flowchart TD
    T0["TASK-100: Wave 0 — Foundation, DB Schema & API Contracts"]
    T1["TASK-101: Wave 1 — [Backend] Core Write/Mutation Slice"]
    T2["TASK-102: Wave 1 — [Backend] Read, Search & Pagination Slice"]
    T3["TASK-103: Wave 1 — [Frontend] Feature UI, Store & API Integration"]
    T0 --> T1
    T0 --> T2
    T0 --> T3
```

### 4.2. Матрица вертикальных подзадач и статус изоляции файлов

| Волна | Task ID | Название PR-среза | Стек / Тип | Размер | Затронутые пакеты / директории (Isolation Scope) | Зависит от | Спецификация подзадачи |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| **Wave 0** | **[TASK-100]** | Foundation: Contracts, Migrations & Domain | `Foundation` | `S` | `api/`, `db/migrations/`, `internal/domain/` | — | [TASK-100.md](file:///docs/epics/<epic_id>/tasks/TASK-100_foundation.md) |
| **Wave 1** | **[TASK-101]** | Core Mutation Flow (`POST/PUT`) | `Backend` `[Parallel]` | `M` | `internal/repository/`, `internal/usecase/`, `internal/handlers/` | `TASK-100` | [TASK-101.md](file:///docs/epics/<epic_id>/tasks/TASK-101_core_mutation.md) |
| **Wave 1** | **[TASK-102]** | Read & Query Flow (`GET/List`) | `Backend` `[Parallel]` | `S` | `internal/repository/`, `internal/usecase/`, `internal/handlers/` | `TASK-100` | [TASK-102.md](file:///docs/epics/<epic_id>/tasks/TASK-102_read_query.md) |
| **Wave 1** | **[TASK-103]** | UI Widget, State & Forms | `Frontend` `[Parallel]` | `M` | `src/features/`, `src/entities/`, `src/shared/api/` | `TASK-100` | [TASK-103.md](file:///docs/epics/<epic_id>/tasks/TASK-103_frontend_ui.md) |

---

## 🏛️ 5. Журнал архитектурных развилок и уточнений (Grill-Me & Micro-ADR Log)

* **[Решение 1]:** [Вопрос / Серая зона из ТЗ]
  - **Принятый вариант:** [Выбранное архитектурное или продуктовое решение и его обоснование]
