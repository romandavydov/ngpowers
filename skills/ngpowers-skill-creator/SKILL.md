---
name: ngpowers-skill-creator
description: >
  Создать новый кастомный навык (Skill) для NGPowers.
  Активировать при запросах: «создай навык», «new skill», «create skill».
---

Скилл для создания новых навыков.

## Процесс

1. Спроси у пользователя:
   - Название навыка
   - Описание (когда активировать)
   - Основные инструкции
2. Создай структуру:
   ```
   skills/<skill-name>/
   ├── SKILL.md    # Основной файл навыка с YAML frontmatter
   └── metadata.md # Метаданные
   ```
3. Проверь, что навык корректен:
   - YAML frontmatter с `name`, `description`
   - Markdown body с инструкциями
4. Сообщи пользователю путь к навыку