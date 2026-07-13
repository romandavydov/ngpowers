---
name: ngpowers-playwright-e2e
description: Лучшие практики E2E-тестирования на Playwright для TypeScript. Шаблоны проектирования (POM) с кастомными фикстурами, локаторы на базе доступности, оптимизация сети и устранение флейки-тестов.
---

# Стандарты E2E-тестирования на Playwright

Это руководство определяет стандарты, правила и лучшие практики для написания, поддержки и отладки сквозных (End-to-End, E2E) тестов на Playwright.

---

## 1. Стратегия локаторов: доступность и фокус на пользователе

Тесты должны взаимодействовать с интерфейсом точно так же, как это делал бы реальный пользователь. Запрещено привязывать локаторы к внутренним CSS-классам или структуре XPath-дерева.

### Приоритет выбора локаторов:
1. **`page.getByRole(role, options)`**: Выбор по доступности (ARIA-ролям).
   ```typescript
   // Отлично
   await page.getByRole('button', { name: 'Войти' }).click();
   await page.getByRole('heading', { name: 'Личный кабинет' }).toBeVisible();
   ```
2. **`page.getByLabel(label)`**: Для полей форм, имеющих связанные теги `<label>`.
   ```typescript
   await page.getByLabel('Электронная почта').fill('user@domain.local');
   ```
3. **`page.getByPlaceholder(placeholder)`**: Для полей ввода без лейблов, но с понятным плейсхолдером.
   ```typescript
   await page.getByPlaceholder('••••••••').fill('MySecret123!');
   ```
4. **`page.getByText(text)`**: Для поиска статического текста (уведомления, плашки, ошибки).
   ```typescript
   await expect(page.getByText('Пароль успешно изменен')).toBeVisible();
   ```
5. **`page.getByTestId(id)`**: Зарезервировано для сложных интерактивных компонентов, где локаторы доступности не применимы.
   * Тестируемые элементы должны содержать атрибут `data-qa`.
   * Атрибут `data-qa` задан в качестве тест-id в `playwright.config.ts`:
     ```typescript
     // playwright.config.ts
     use: {
       testIdAttribute: 'data-qa',
     }
     ```
   ```typescript
   // Отлично
   await page.getByTestId('otp-input').fill('123456');
   ```

### Строгие запреты:
* ❌ **Никогда** не пишите сырые CSS-классы или XPath-селекторы (например, `page.locator('div.flex > button.btn-primary')`).
* ❌ **Никогда** не выбирайте элементы по чистому имени тега (`page.locator('button')`), если только поиск не изолирован внутри конкретного контейнера.
* 🔄 **Гибридный локатор для обратной совместимости**: Если компонент изменяет свои стили или находится в процессе рефакторинга, используйте метод `.or()` для выбора одного из вариантов:
  ```typescript
  const submitBtn = this.page.getByTestId('submit-button')
    .or(this.page.getByRole('button', { name: 'Сохранить' }));
  ```

---

## 2. Настройка тестов, QAAPI и быстрая авторизация (в обход формы входа)

Для ускорения выполнения тестов **запрещено** выполнять долгие предварительные действия (регистрацию, подтверждение почты через Mailpit, создание способов оплаты) через UI браузера. Вместо этого используйте сервисы API тестирования (`qaapi`) для мгновенного наполнения базы данных.

### Схема подготовки данных и быстрой авторизации:
1. **Очистка БД**: Вызовите `qaCleanDB()` перед началом тестов.
2. **Создание пользователя**: Вызовите `qaCreateUser(email, nickname)` для мгновенного создания верифицированного пользователя напрямую в базе данных (в обход ввода OTP).
3. **Наполнение данными**: Вызовите `qaSetupShipping()` и `qaSetupPayment()` для добавления необходимых настроек пользователя напрямую через SQL-запросы.
4. **Инъекция сессии (Fast Auth)**: Используйте функцию `injectAuth(page, user, token)` для мгновенной записи JWT и данных сессии в `localStorage` и cookies браузера. Это позволит переходить на защищенные экраны без прохождения формы авторизации.

**Пример структуры тестов (`tests/marketplace.spec.ts`):**
```typescript
import { test, expect } from '../utils/fixtures';
import { createTestUser } from '../utils/auth';
import { qaCreateUser, qaCleanDB, qaSetupShipping, qaSetupPayment } from '../utils/qaapi-client';
import { injectAuth } from '../utils/auth';

test.describe('Marketplace Features', () => {
  const seller = createTestUser('seller');
  const buyer = createTestUser('buyer');
  let sellerToken: string;
  let buyerToken: string;

  test.beforeAll(async () => {
    // 1. Очищаем БД перед началом тестов
    await qaCleanDB();

    // 2. Создаем и настраиваем продавца через QAAPI
    const s = await qaCreateUser(seller.email, seller.nickname);
    sellerToken = s.access_token;
    await qaSetupShipping(s.id, s.access_token);
    await qaSetupPayment(s.id, s.access_token);

    // 3. Создаем покупателя через QAAPI
    const b = await qaCreateUser(buyer.email, buyer.nickname);
    buyerToken = b.access_token;
    buyer.id = b.id;
  });

  test('should purchase item instantly', async ({ page }) => {
    // 4. Инъекция сессии авторизации для покупателя (Fast Auth)
    await injectAuth(page, buyer, buyerToken);

    // 5. Переходим сразу на страницу лота
    await page.goto('/listings/some-listing-id');
    await page.waitForLoadState('networkidle');

    // Выполняем действия теста...
  });
});
```

---

## 3. Шаблон Page Object Model (POM) и фикстуры (Fixtures)

Мы используем **Кастомные Фикстуры (Custom Fixtures)** для инициализации и внедрения объектов страниц (POM). Это избавляет тесты от дублирования кода создания экземпляров классов страниц.

### Правила написания Page Object:
- Файлы страниц должны располагаться в каталоге `pages/` (например, `pages/LoginPage.ts`).
- Все классы страниц должны наследоваться от общего `BasePage` и принимать объект `page: Page` в конструктор.
- Локаторы объявляются как свойства класса с модификатором `readonly` и инициализируются через методы доступности (accessibility-first).
- Методы POM описывают действия пользователя.
- ❌ **Никаких проверок (Assertions) внутри Page Object**: Все проверки `expect(...)` пишутся непосредственно в `.spec.ts` файлах тестов. Классы страниц только возвращают локаторы, значения или вызывают переходы.

**Пример Page Object (`pages/AuthPage.ts`):**
```typescript
import { Page } from '@playwright/test';
import { BasePage } from './BasePage';

export class AuthPage extends BasePage {
  readonly emailInput = this.page.getByLabel('Электронная почта');
  readonly passwordInput = this.page.getByPlaceholder('••••••••');
  readonly submitButton = this.page.getByTestId('submit-button');

  async login(email: string, pass: string) {
    await this.emailInput.fill(email);
    await this.passwordInput.fill(pass);
    await this.submitButton.click();
  }
}
```

### Настройка фикстур (`utils/fixtures.ts`):
Зарегистрируйте все страницы как фикстуры теста, чтобы Playwright автоматически изолировал и внедрял их в тесты:

```typescript
import { test as base } from '@playwright/test';
import { AuthPage } from '../pages/AuthPage';
import { MarketplacePage } from '../pages/MarketplacePage';

type PageFixtures = {
  authPage: AuthPage;
  marketPage: MarketplacePage;
};

export const test = base.extend<PageFixtures>({
  authPage: async ({ page }, use) => {
    const auth = new AuthPage(page);
    await auth.optimizeNetwork(); // Блокировка рекламных и тяжелых шрифтовых запросов
    await use(auth);
  },
  marketPage: async ({ page }, use) => {
    await use(new MarketplacePage(page));
  },
});

export { expect } from '@playwright/test';
```

**Использование фикстур в тестах (`tests/auth.spec.ts`):**
```typescript
// Отлично — лаконичный код без ручного создания new AuthPage(page)
import { test, expect } from '../utils/fixtures';

test('should login successfully', async ({ authPage, page }) => {
  await authPage.navigate('/auth');
  await authPage.login('test@domain.local', 'Password123!');
  await expect(page).toHaveURL('/');
});
```

---

## 4. Параллельный запуск и изоляция данных

Все тесты должны выполняться параллельно без влияния на общие данные и тестовые сущности.

### Генерация уникальных данных для воркеров:
Для исключения коллизий добавляйте к именам создаваемых пользователей, почтовым адресам и сущностям уникальный индекс воркера Playwright (`process.env.TEST_WORKER_INDEX`):

```typescript
import { test } from '../utils/fixtures';
import crypto from 'crypto';

test('create listing', async ({ marketPage }) => {
  const workerId = process.env.TEST_WORKER_INDEX ?? '0';
  const uniqueId = crypto.randomUUID().slice(0, 8);
  
  // Уникальный почтовый адрес для данного потока тестирования
  const testUserEmail = `user_w${workerId}_${uniqueId}@domain.local`;
  // Выполнение шагов теста...
});
```

---

## 5. Умное ожидание и Web-First проверки

Playwright имеет встроенные механизмы автоматических повторных попыток поиска элементов.

### Строгие запреты:
* ❌ **Запрещено**: Использовать `page.waitForTimeout(ms)` или любые другие методы принудительного сна. Это делает тесты медленными и нестабильными (flaky).
* ❌ **Запрещено**: Использовать проверки без повторных попыток:
  ```typescript
  // ПЛОХО — упадет сразу, если баннер появится на 50мс позже
  expect(await page.locator('.success-banner').isVisible()).toBe(true);
  ```
* ✅ **Обязательно**: Использовать асинхронные Web-First Assertions, которые опрашивают DOM и ждут появления нужного состояния до 5 секунд по умолчанию:
  ```typescript
  // ХОРОШО — Playwright будет ждать появления баннера
  await expect(page.locator('.success-banner')).toBeVisible();
  await expect(page.locator('.submit-btn')).toBeDisabled();
  await expect(page).toHaveURL('/dashboard');
  ```

---

## 6. Оптимизация сетевых запросов

Для ускорения выполнения тестов на 20-30% отфильтровывайте и блокируйте запросы к рекламным пикселям, счетчикам аналитики, тяжелым внешним шрифтам и видеофайлам внутри метода `BasePage.ts`:

```typescript
async optimizeNetwork() {
  await this.page.route('**/*', (route) => {
    const url = route.request().url();
    if (
      url.includes('google-analytics') ||
      url.includes('yandex.ru') ||
      url.includes('facebook') ||
      url.endsWith('.woff2') ||
      url.endsWith('.woff') ||
      url.endsWith('.ttf') ||
      (url.endsWith('.png') && !url.includes('avatars') && !url.includes('cards')) ||
      (url.endsWith('.jpg') && !url.includes('avatars') && !url.includes('cards')) ||
      url.endsWith('.gif') ||
      url.endsWith('.mp4')
    ) {
      route.abort();
    } else {
      route.continue();
    }
  });
}
```

---

## 7. Тестирование адаптивности Mobile & PWA

Для проверки стабильности и качества верстки на мобильных экранах (PWA) E2E-тесты должны включать мобильные сценарии валидации:

### Эмуляция мобильных устройств
Настраивайте профили тестов с помощью встроенных пресетов мобильных устройств:
```typescript
import { test, expect } from '@playwright/test';
import { devices } from '@playwright/test';

test.describe('Mobile Public Profile tests', () => {
  // Эмуляция экрана iPhone 13
  test.use({ ...devices['iPhone 13'] });

  test('should render profile statistics above the fold', async ({ page }) => {
    await page.goto('/users/gOgna');
    
    // Проверка отображения мобильного блока статистики
    const statsContainer = page.locator("[data-qa='statistics-mobile']");
    await expect(statsContainer).toBeVisible();
    
    // Проверка размеров зоны касания (не менее 44px)
    const writeBtn = page.getByRole('button', { name: 'Написать' });
    const box = await writeBtn.boundingBox();
    expect(box?.width).toBeGreaterThanOrEqual(44);
    expect(box?.height).toBeGreaterThanOrEqual(44);
  });
});
```

### Ключевые точки проверки мобильного вида:
1. **Отсутствие горизонтального скролла**: Убедитесь, что ширина контента `document.documentElement.scrollWidth` не превышает ширину окна `window.innerWidth`.
2. **Размеры интерактивных зон**: Кнопки и поля ввода должны быть размером не менее **44x44px** для исключения ложных кликов пальцем.
3. **Приоритет контента "above the fold"**: Важные контрольные элементы должны отображаться в верхней части экрана, без необходимости долгого прокручивания.

---

## 8. Отладка и устранение флейки-тестов (Flaky Tests)

Если тест падает в CI (GitLab CI / GitHub Actions), но успешно проходит локально, обычно это связано с **ресурсным голоданием** на агентах сборки.

### Утилиты локальной отладки:
1. **Режим UI**: Интерактивный запуск тестов с отображением шагов.
   ```bash
   npx playwright test --ui
   ```
2. **Trace Viewer**: Просмотр логов действий, консольных ошибок, сетевой активности и состояния DOM на каждом шаге упавшего теста.
   - Настройка в `playwright.config.ts`:
     ```typescript
     use: {
       trace: 'on-first-retry', // Снимать трассировку только при повторе упавшего теста
     }
     ```
   - Запуск просмотра отчетов:
     ```bash
     npx playwright show-report
     ```

### Симуляция условий CI (CPU Throttling):
Для воспроизведения падения тестов локально, искусственно замедлите процессор в 4-6 раз внутри CDP-сессии (Chrome DevTools Protocol):

```typescript
import { test } from '../utils/fixtures';

test.describe('Robust features', () => {
  test.beforeEach(async ({ page }) => {
    // Имитация медленного процессора CI-раннера
    const cdpSession = await page.context().newCDPSession(page);
    await cdpSession.send('Emulation.setCPUThrottlingRate', { rate: 4 });
  });

  test('robust transaction flow', async ({ marketPage }) => {
    // Запуск теста на медленном CPU выявит скрытые асинхронные гонки
  });
});
```

### Стресс-тестирование исправлений:
Перед тем как считать тест успешно исправленным, запустите его циклически не менее 20 раз:
```bash
npx playwright test tests/my-test.spec.ts --repeat-each 20
```