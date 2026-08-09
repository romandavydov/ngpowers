# Master Specification & Epic Decomposition: [Название Эпика/ТЗ] ([epic-id])

> [!IMPORTANT]
> Это референтный мастер-документ декомпозиции Эпика (Master Epic Decomposition & Gap Analysis) для PSDD.
> Содержит дерево исходных требований спецификации, результат Gap Analysis (As-Is vs To-Be), вертикальную нарезку подзадач по эндпоинтам/методам и реестр персональных спецификаций подзадач.

---

## 🎯 1. Обзор Эпика и бизнес-цель
* **Идентификатор Эпика/ТЗ:** [EPIC-ID / Ticket Key / Short Name]
* **Бизнес-цель:** [Какую глобальную задачу решает данный Эпик/ТЗ?]
* **Дерево документов спецификации (Knowledge Base Tree):**
  - 🏠 **[Корневой документ ТЗ / Master Spec]** ([URL_или_Путь_к_файлу])
    - 📄 **[Подстраница 1 / Вызовы API]** ([URL_или_Путь])
    - 📄 **[Подстраница 2 / Требования к БД]** ([URL_или_Путь])

---

## 🧭 2. Сравнительный анализ кодовой базы (Gap Analysis: As-Is vs To-Be)

### 📊 Матрица покрытия кодовой базы
* **Существующие модули и компоненты (As-Is):**
  - **[internal/domain/user.go](file:///internal/domain/user.go)** — Существующие доменные структуры.
  - **[internal/handlers/http/routes.go](file:///internal/handlers/http/routes.go)** — Существующие HTTP роуты.
* **Отсутствующие модули и доработки (To-Be):**
  - **[NEW] [api/openapi/users_v1.yaml](file:///api/openapi/)** — OpenAPI спецификация контрактов.
  - **[NEW] [db/migrations/002_add_users_table.sql](file:///db/migrations/)** — Миграции БД пользователей.
  - **[NEW] [internal/usecase/user/](file:///internal/usecase/user/)** — Методы бизнес-логики пользователей.

---

## 🔌 3. Вертикальные подзадачи и PR-срезы (Vertical Endpoint Slices)

> [!TIP]
> Каждая задача изолирована: **Task 0** создает всю платформу (контракты, кодогенерацию, DDL, базовые структуры), а последующие задачи под каждую ручку/метод реализуют сквозную бизнес-логику (репозиторий -> сервис -> хэндлер -> тесты).

### 🏗️ Task 0: Фундамент платформы (Foundation, Schemas & Codegen) — 1 MR/PR
* **[Subtask 0] [TASK-100]** — **[Foundation & Contracts Setup]**
  - **Область изменений:** OpenAPI/Protobuf контракты, конфигурация кодогенерации, DDL миграции БД и базовые структуры доменных моделей.
  - **Спецификация задачи:** [TASK-100_foundation.md](file:///docs/epics/<parent_id>/tasks/TASK-100_foundation.md)

### 🔌 Task 1..N: Вертикальные эндпоинты/методы (Vertical Method Slices)
* **[Subtask 1] [TASK-101]** — **[POST /users — Создание пользователя]**
  - **Область изменений:** `internal/repository/`, `internal/service/`, `internal/handler/`, `tests/`
  - **Спецификация задачи:** [TASK-101_create_user.md](file:///docs/epics/<parent_id>/tasks/TASK-101_create_user.md)
* **[Subtask 2] [TASK-102]** — **[GET /users/{id} — Получение пользователя]**
  - **Область изменений:** `internal/repository/`, `internal/service/`, `internal/handler/`, `tests/`
  - **Спецификация задачи:** [TASK-102_get_user.md](file:///docs/epics/<parent_id>/tasks/TASK-102_get_user.md)
* **[Subtask 3] [TASK-103]** — **[PUT /users/{id} — Обновление пользователя]**
  - **Область изменений:** `internal/repository/`, `internal/service/`, `internal/handler/`, `tests/`
  - **Спецификация задачи:** [TASK-103_update_user.md](file:///docs/epics/<parent_id>/tasks/TASK-103_update_user.md)
* **[Subtask 4] [TASK-104]** — **[DELETE /users/{id} — Удаление пользователя]**
  - **Область изменений:** `internal/repository/`, `internal/service/`, `internal/handler/`, `tests/`
  - **Спецификация задачи:** [TASK-104_delete_user.md](file:///docs/epics/<parent_id>/tasks/TASK-104_delete_user.md)

---

## 🔄 4. Реестр созданных подзадач и статус Фазы 0 (`ngpowers-purpose`)

| Subtask ID | Название подзадачи | Метод / Тип | Спецификация подзадачи | Артефакт Фазы 0 (`purpose.md`) |
| :--- | :--- | :--- | :--- | :--- |
| **[TASK-100]** | Foundation & Contracts | Task 0 (Foundation) | [TASK-100.md](file:///docs/epics/<parent_id>/tasks/TASK-100_foundation.md) | [purpose.md](file:///docs/active/TASK-100_foundation/purpose.md) |
| **[TASK-101]** | Create User | `POST /users` | [TASK-101.md](file:///docs/epics/<parent_id>/tasks/TASK-101_create_user.md) | [purpose.md](file:///docs/active/TASK-101_create_user/purpose.md) |
| **[TASK-102]** | Get User | `GET /users/{id}` | [TASK-102.md](file:///docs/epics/<parent_id>/tasks/TASK-102_get_user.md) | [purpose.md](file:///docs/active/TASK-102_get_user/purpose.md) |
| **[TASK-103]** | Update User | `PUT /users/{id}` | [TASK-103.md](file:///docs/epics/<parent_id>/tasks/TASK-103_update_user.md) | [purpose.md](file:///docs/active/TASK-103_update_user/purpose.md) |
| **[TASK-104]** | Delete User | `DELETE /users/{id}` | [TASK-104.md](file:///docs/epics/<parent_id>/tasks/TASK-104_delete_user.md) | [purpose.md](file:///docs/active/TASK-104_delete_user/purpose.md) |

---

## 🛑 5. Серые зоны и архитектурные решения (Grill-Me Log)
- **Вопрос 1:** [Какова схема кодогенерации по OpenAPI?]
  - **Решение:** [Используется `oapi-codegen` для генерации Go типов и интерфейсов хэндлера.]

