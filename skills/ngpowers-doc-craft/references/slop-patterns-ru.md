# Russian Anti-Slop Patterns & Infostyle Catalog

Synthesized from `uniqaiapp/deslop-ru`, `thevseprod/humanizer-ru`, `artgas1/infostyle-skill`, and `codemistake/human-writing` for Russian engineering artifacts.

## 1. English-to-Russian AI Calques (Кальки)

Replace literal LLM translations from English with direct Russian technical prose:

| Slop Pattern | Why It Fails | Direct Engineering Replacement |
| :--- | :--- | :--- |
| «стоит отметить, что…» / «важно подчеркнуть, что…» | Throat-clearing filler; adds zero information | Drop the opener; start directly with the fact |
| «в современном мире» / «в эпоху стремительного развития» | Generic essay intro | State the concrete project problem or bottleneck |
| «давайте погрузимся» / «давайте рассмотрим подробнее» | Conversational chatbot artifact | Use a concise heading or list directly |
| «играет ключевую роль» / «является ключевым аспектом» | Puffed significance without mechanism | Explain *what* component does *how* |
| «является свидетельством того» / «служит подтверждением» | Verbose passive padding | «подтверждает», «показывает» + metric |
| «открывает новые горизонты» / «выводит на новый уровень» | Marketing fluff | State exact capability or measurable gain |
| «не просто X, а Y» / «не только A, но и B» (abuse) | Formulaic binary contrast | State Y directly as a concrete fact |
| «бесшовная интеграция» / «целостный/холистический подход» | Buzzword calque (*seamless*, *holistic*) | Name the exact protocol, adapter, or API contract |

## 2. Канцелярит и отглагольные существительные (Инфостиль)

Convert passive noun-chains into active verbs with clear subjects:

- **Слабо:** «осуществляется реализация механизма валидации» -> **Сильно:** «сервис валидирует…»
- **Слабо:** «производится выполнение миграции данных» -> **Сильно:** «миграция переносит…»
- **Слабо:** «обеспечивается функционирование системы в рамках данного решения» -> **Сильно:** «модуль поддерживает работу…»
- **Слабо:** «на данный момент времени» / «в настоящий момент» -> **Сильно:** «сейчас» (or drop)
- **Слабо:** «данный функционал позволяет пользователям осуществлять поиск» -> **Сильно:** «поиск фильтрует заказы по…»
- **Слабо:** «в целях повышения эффективности» -> **Сильно:** «чтобы сократить время ответа с 400 мс до 80 мс»
- **Слабо:** «представляет собой», «является инструментом для» -> **Сильно:** «—» or direct verb

## 3. Unverifiable Weasel Words (Голословные оценки)

In `purpose.md`, `prd.md`, `service_spec.md`, and `walkthrough.md`, banned without numbers, units (`ms`, `RPS`, `%`, `p95`, `SLA`), or concrete mechanism on the same line:

- «быстро», «молниеносно», «высокая производительность» -> specify latency (`p95 <= 120 мс` at `1000 RPS`) or ask `TODO(metric):`.
- «максимально эффективно», «оптимальным образом» -> specify algorithm, complexity, or resource cap.
- «интуитивно понятный», «удобный интерфейс» -> specify UX flow, step count, or accessibility criterion.
- «надежный и масштабируемый» -> specify retry policy, circuit breaker threshold, or horizontal scaling limit.

## 4. Structural & Formatting Tells

1. **Decorative Emoji Spam:** Strip emojis (`🎯`, `🚀`, `📋`, `💡`, `✅`) from Markdown headings and regular prose bullets. Keep only status cells in tables or explicit gate markers when required by a template.
2. **Em-Dash (`—`) Overuse:** Limit `—` in prose paragraphs; do not split every second sentence with paired dashes. *(Exception: `[ADDED] [path](file:///...) — description` delta lines are protected.)*
3. **Bold-Lead Bullet Walls:** Avoid 7+ consecutive bullets all formatted as `- **Термин:** пояснение`. Group into a compact table or short plain-prose bullets.
4. **Hollow Conclusions:** Delete closing paragraphs starting with «Таким образом, данное решение…», «В заключение можно сказать…», «Всё это вместе позволяет…».
5. **Metronomic Cadence:** Mix short factual sentences (5–12 words) with medium technical explanations (15–25 words). Split sentences exceeding 40 words.

## 5. Before -> After Examples (Artifacts)

### `purpose.md`
- **Before:** «В современном быстро меняющемся мире важно отметить, что данное решение представляет собой комплексный подход к бесшовной оптимизации взаимодействия с пользователями и позволяет максимально эффективно осуществлять обработку заказов.»
- **After:** «Сервис сокращает время оформления заказа с 4 шагов до 2 и удерживает p95 ответа API ниже 150 мс при нагрузке до 500 RPS. Это снижает долю брошенных корзин на этапе оплаты.»

### `walkthrough.md`
- **Before:** «В рамках данной задачи была осуществлена успешная реализация нового модуля. Всё работает стабильно, быстро и надёжно, что является свидетельством высокого качества проделанной работы.»
- **After:** «Добавлен ограничитель частоты запросов в `internal/middleware/ratelimit.go` (100 req/min на IP, алгоритм token bucket). Юнит-тесты (`go test -race ./...`) и `ngpowers owasp-scan` прошли без ошибок; покрытие пакета — 87%.»
