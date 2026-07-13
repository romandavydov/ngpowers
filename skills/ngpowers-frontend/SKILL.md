---
name: ngpowers-frontend
description: Руководство по разработке фронтенда на React 19 / Next.js 15+, включая App Router, SPA-приложения, Zustand и ShadCN.
---

# Руководство по разработке фронтенда на React 19 и Next.js 15+

Этот навык предоставляет исчерпывающие инструкции по работе с React 19, Next.js App Router, SPA-приложениями на базе Vite, TypeScript, Zustand и библиотекой компонентов ShadCN.

---

## 1. Базовые принципы React и TypeScript

- **Минимизация состояния**: Держите локальное состояние компонентов минимальным. Поднимайте состояние (lift state up) только при реальной необходимости. Для легковесного глобального стейта используйте Zustand.
- **Валидация форм с Zod и react-hook-form**: Всегда оборачивайте поля ввода в `react-hook-form` и выполняйте валидацию схем на стороне клиента перед отправкой данных на сервер.
  ```typescript
  import { useForm } from 'react-hook-form'
  import { zodResolver } from '@hookform/resolvers/zod'
  import { z } from 'zod'

  const schema = z.object({
    email: z.string().email(),
  })

  export function Form() {
    const { register, handleSubmit, formState: { errors } } = useForm({
      resolver: zodResolver(schema),
    })
    const onSubmit = (data) => console.log(data)
    return (
      <form onSubmit={handleSubmit(onSubmit)}>
        <input {...register('email')} />
        {errors.email && <span>{errors.email.message}</span>}
      </form>
    )
  }
  ```

---

## 2. Стандарты для Next.js 15+ (SSR / App Router)
*Эти правила применяются строго при работе внутри приложений Next.js (определяется наличием `next.config.js` или зависимостей в `package.json`).*

- **RSC по умолчанию**: Проектируйте компоненты как React Server Components (RSC) для минимизации размера клиентской сборки. Используйте клиентские компоненты (`'use client'`) только при необходимости интерактивности (обработчики событий, стейт-хуки, браузерные API).
- **Типизированные Server Actions**: Для мутаций данных используйте Server Actions, обернутые в `next-safe-action` и валидируемые через схемы Zod.
  ```typescript
  'use server'
  import { createSafeActionClient } from 'next-safe-action'
  import { z } from 'zod'

  const client = createSafeActionClient()
  export const updateAction = client
    .schema(z.object({ id: z.string() }))
    .action(async ({ parsedInput }) => {
      return { success: true }
    })
  ```

---

## 3. Стандарты для чистых React SPA (Client-Side Rendering)
*Эти правила применяются строго при работе внутри React Single Page Applications (определяется наличием `vite.config.ts` или Webpack конфигурации).*

- **Роутинг**: Используйте `react-router-dom` для роутинга на клиенте. Группируйте страницы логически и используйте ленивую загрузку (`React.lazy`) для роутов для уменьшения размеров чанков.
- **Запросы на стороне клиента**: Используйте TanStack Query (React Query) или типизированные fetch-клиенты для асинхронного получения данных. Кэшируйте результаты и избегайте дублирования сетевых запросов.
- **Конфигурация Vite**: Убедитесь, что пути настроены через псевдонимы (например, `@/*` указывает на `src/*`) как в `vite.config.ts`, так и в `tsconfig.json`.

---

## 4. Глобальное состояние с Zustand

Используйте Zustand для глобального состояния на клиенте. Делайте хранилища (stores) модульными и сфокусированными.
```typescript
import { create } from 'zustand'

interface Store {
  count: number
  inc: () => void
}

export const useStore = create<Store>((set) => ({
  count: 0,
  inc: () => set((state) => ({ count: state.count + 1 })),
}))
```

---

## 5. Сборка и верификация качества

Для экономии токенов и исключения чтения огромных логов компиляции и линтинга, вы **должны** выполнять сборку и линтинг через локальные обертки триажа:
- **Компиляция проекта**: Запустите `python .ngpowers/skills/ngpowers-frontend/scripts/triage_frontend.py build` (или из папки `.agents/` соответственно).
- **ESLint и TS Линтинг**: Запустите `python .ngpowers/skills/ngpowers-frontend/scripts/triage_frontend.py lint`.

Эти скрипты выполняют проверки, отфильтровывают предупреждения и возвращают ИИ лаконичный JSON-отчет с топ-3 ошибками в случае сбоя.

---

## 6. Адаптивность Mobile-First и PWA

При любых изменениях во фронтенде (HTML-разметка, React-компоненты, стили Tailwind) вы ДОЛЖНЫ гарантировать полную адаптивность под мобильные экраны и PWA-интерфейсы:
- **Оптимизация под мобильные экраны**: Всегда проектируйте интерфейсы по принципу Mobile-First. Элементы должны аккуратно перестраиваться на узких экранах (начиная от 320px-375px) без горизонтальной прокрутки.
- **Удобство касаний**: Интерактивные элементы (кнопки, ссылки, поля ввода) на мобильных экранах должны иметь размер интерактивной зоны не менее **44x44px** (стандартный размер зоны касания) для удобства пальцевого ввода.
- **Динамический поток контента**: Выстраивайте сетки Grid и Flex-контейнеры так, чтобы элементы корректно переносились на узких экранах, а ключевые целевые действия оставались видны без прокрутки.
