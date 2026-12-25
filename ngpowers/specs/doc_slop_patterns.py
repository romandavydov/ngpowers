#!/usr/bin/env python3
"""Curated RU/EN anti-slop pattern banks, regexes, weights, and profile sets."""

from __future__ import annotations

import re
from typing import Dict, List, Set, Tuple


CATEGORY_WEIGHTS: Dict[str, int] = {
    "ru_calque": 5,
    "ru_bureaucracy": 4,
    "en_buzzword": 5,
    "en_filler": 5,
    "binary_contrast": 6,
    "weasel_words": 3,
}

# --- Curated Lexical & Structural Pattern Banks (137 patterns) ---

RU_CALQUE_PATTERNS: List[Tuple[str, str]] = [
    (r"\bстоит отметить\b", "Уберите вводный штамп — начните с факта"),
    (r"\bважно отметить\b", "Уберите вводный штамп — сразу сформулируйте требование/факт"),
    (r"\bважно подчеркнуть\b", "Уберите усилитель — оставьте само утверждение"),
    (r"\bнельзя не отметить\b", "Уберите двойное отрицание и вводную воду"),
    (r"\bследует отметить\b", "Перейдите сразу к сути без вводного оборота"),
    (r"\bдавайте погрузимся\b", "Уберите чат-ботскую кальку (Let's dive in)"),
    (r"\bдавайте рассмотрим подробнее\b", "Замените на прямой заголовок раздела"),
    (r"\bв современном мире\b", "Удалите публицистическое клише"),
    (r"\bв эпоху стремительного\b", "Удалите публицистическое клише"),
    (r"\bв сегодняшнем быстро меняющемся\b", "Удалите кальку (today's fast-paced world)"),
    (r"\bиграет ключевую роль\b", "Опишите конкретный механизм вместо абстрактной роли"),
    (r"\bявляется ключевым аспектом\b", "Назовите конкретную функцию или ограничение"),
    (r"\bявляется свидетельством того\b", "Замените на «подтверждает» или «показывает» с фактом"),
    (r"\bслужит ярким подтверждением\b", "Уберите эмоциональный штамп"),
    (r"\bоткрывает новые горизонты\b", "Замените на конкретный измеримый эффект"),
    (r"\bвыводит на новый уровень\b", "Укажите конкретную метрику улучшения"),
    (r"\bкраеугольным камнем\b", "Замените на точное архитектурное понятие"),
    (r"\bпроливает свет на\b", "Замените на «показывает» или «объясняет»"),
    (r"\bцелостный подход\b", "Калька (holistic approach) — перечислите конкретные шаги"),
    (r"\bхолистический подход\b", "Калька (holistic) — опишите конкретные компоненты"),
    (r"\bбесшовная интеграция\b", "Калька (seamless) — укажите протокол и контракт"),
    (r"\bбесшовно\b", "Калька (seamlessly) — опишите механику перехода/синхронизации"),
    (r"\bнавигация по сложному ландшафту\b", "Удалите метафорическую кальку"),
    (r"\bдинамичный ландшафт\b", "Удалите метафорическую кальку"),
    (r"\bпрорывное решение\b", "Замените на конкретную характеристику"),
    (r"\bменяет правила игры\b", "Калька (game-changer) — укажите бизнес-эффект"),
    (r"\bбогатая экосистема\b", "Укажите конкретные библиотеки/интеграции"),
    (r"\bв конечном сч[её]те\b", "Удалите лишнюю вводную связку"),
    (r"\bподводя итог\b", "Сформулируйте конкретный вывод без клише"),
    (r"\bтаким образом, данное решение\b", "Удалите пустое резюме; оставьте конкретику"),
    (r"\bв заключение стоит сказать\b", "Удалите шаблонную концовку"),
    (r"\bбез сомнения\b", "Уберите голословный усилитель"),
    (r"\bнесомненно\b", "Уберите оценочное вводное слово"),
    (r"\bочевидно, что\b", "Если очевидно — не пишите «очевидно»; дайте факт"),
    (r"\bболевая точка\b", "Калька (pain point) — назовите конкретную проблему"),
]

RU_BUREAUCRACY_PATTERNS: List[Tuple[str, str]] = [
    (r"\bв рамках данного\b", "Канцелярит — уберите «в рамках данного»"),
    (r"\bв рамках настоящ\w+\b", "Канцелярит — назовите документ/задачу прямо"),
    (r"\bна данный момент времени\b", "Замените на «сейчас» или уберите"),
    (r"\bв настоящий момент времени\b", "Замените на «сейчас»"),
    (r"\bосуществляется реализац\w+\b", "Пассивный канцелярит — используйте активный глагол"),
    (r"\bосуществляется выполнени\w+\b", "Замените на активный глагол («выполняет»)"),
    (r"\bосуществляется проверк\w+\b", "Замените на «проверяет»"),
    (r"\bосуществляется обработк\w+\b", "Замените на «обрабатывает»"),
    (r"\bпроизводится выполнени\w+\b", "Замените отглагольное сочетание активным глаголом"),
    (r"\bпроизводится запис\w+\b", "Замените на «записывает»"),
    (r"\bобеспечивается функционировани\w+\b", "Замените на прямое действие компонента"),
    (r"\bданный функционал\b", "Жаргон/канцелярит — назовите конкретную функцию или модуль"),
    (r"\bпозволяет пользователям осуществлять\b", "Сократите: «позволяет <инфинитив>» или «пользователь может <глагол>»"),
    (r"\bв целях повышения\b", "Замените на «чтобы повысить» + метрика"),
    (r"\bв целях обеспечения\b", "Замените на «чтобы обеспечить» или «для»"),
    (r"\bпредставляет собой\b", "Часто лишнее — замените на «—» или точный глагол"),
    (r"\bявляется инструментом для\b", "Укажите действие напрямую"),
    (r"\bкомплексный подход\b", "Раскройте, из каких именно шагов состоит решение"),
    (r"\bширокий спектр\b", "Перечислите конкретные элементы вместо «широкого спектра»"),
    (r"\bряд преимуществ\b", "Назовите 1–3 конкретных преимущества с фактами"),
    (r"\bвысокая степень\b", "Укажите измеримый критерий вместо «высокой степени»"),
    (r"\bна регулярной основе\b", "Замените на «регулярно» или точный интервал (cron/SLA)"),
    (r"\bв случае возникновения\b", "Замените на «при» или «если возникает»"),
    (r"\bпосредством использования\b", "Замените на «через» или «с помощью»"),
    (r"\bс использованием механизма\b", "Назовите механизм прямо («через Redis lock»)"),
    (r"\bв целях оптимизации\b", "Укажите, какую метрику и на сколько оптимизируем"),
    (r"\bспособствует повышению\b", "Укажите причинно-следственную связь и цифру"),
    (r"\bнаправлено на улучшение\b", "Опишите конкретное изменение поведения"),
    (r"\bфункционирует стабильно\b", "Замените на результаты тестов/SLO"),
    (r"\bпроделанной работы\b", "Канцелярит в отчёте — перечислите изменения и проверки"),
    (r"\bуспешная реализация\b", "Оценочное клише — покажите результат тестами и метриками"),
    (r"\bдолжным образом\b", "Расплывчато — укажите точный критерий корректности"),
    (r"\bв полном объ[её]ме\b", "Укажите конкретный охват или перечень проверок"),
    (r"\bпризван решить\b", "Замените на «решает»"),
    (r"\bзач[её]т чего\b", "Опечатка/канцелярит — используйте «благодаря чему» или разбейте фразу"),
]

EN_BUZZWORD_PATTERNS: List[Tuple[str, str]] = [
    (r"\bdelve(?:s|d|ing)?\b", "Replace 'delve' with 'inspect', 'read', or 'analyze'"),
    (r"\btapestry\b", "Remove decorative AI metaphor 'tapestry'"),
    (r"\btestament to\b", "Replace 'testament to' with direct evidence"),
    (r"\bpivotal\b", "Replace vague 'pivotal' with exact impact"),
    (r"\bvibrant\b", "Remove promotional adjective 'vibrant'"),
    (r"\blandscape\b", "Replace metaphor 'landscape' with exact domain/ecosystem"),
    (r"\bbeacon\b", "Remove metaphor 'beacon'"),
    (r"\bgame[- ]changer\b", "Replace hype term with measurable gain"),
    (r"\bparadigm shift\b", "State the concrete architectural change"),
    (r"\bcutting[- ]edge\b", "Name the exact technology or version"),
    (r"\bever[- ]evolving\b", "Remove filler 'ever-evolving'"),
    (r"\bgroundbreaking\b", "Remove hype adjective 'groundbreaking'"),
    (r"\bseamless(?:ly)?\b", "Replace 'seamless' with protocol/sync mechanism"),
    (r"\bholistic\b", "List the concrete components instead of 'holistic'"),
    (r"\bsynerg(?:y|ies|istic)\b", "Remove corporate buzzword 'synergy'"),
    (r"\bleverag(?:e|es|ed|ing)\b", "Replace 'leverage' with 'use' or 'call'"),
    (r"\bempower(?:s|ed|ing)?\b", "Replace 'empower' with 'allow' or exact capability"),
    (r"\bstreamlin(?:e|es|ed|ing)\b", "Explain how steps/latency are reduced"),
    (r"\bunderscor(?:e|es|ed|ing)\b", "Replace 'underscore' with 'show' or 'confirm'"),
    (r"\bfoster(?:s|ed|ing)?\b", "Use a concrete verb instead of 'foster'"),
    (r"\bembark(?:s|ed|ing)?\b", "Remove narrative cliché 'embark'"),
    (r"\bspearhead(?:s|ed|ing)?\b", "Replace with 'lead' or 'own'"),
    (r"\brobust and scalable\b", "Specify retry, failover, or throughput limits"),
    (r"\bcomprehensive solution\b", "Describe concrete modules instead of 'comprehensive solution'"),
    (r"\bunlock(?:s|ed|ing)?\b", "State the concrete enabled capability"),
    (r"\belevat(?:e|es|ed|ing)\b", "State the exact improvement"),
    (r"\bintricate\b", "Replace 'intricate' with exact structure or dependency"),
    (r"\bfacilitat(?:e|es|ed|ing)\b", "Use a direct active verb"),
    (r"\butiliz(?:e|es|ed|ing)\b", "Replace 'utilize' with 'use'"),
    (r"\btransformative\b", "Remove hype adjective 'transformative'"),
]

EN_FILLER_PATTERNS: List[Tuple[str, str]] = [
    (r"\bit(?:'|’)s worth noting(?: that)?\b", "Delete throat-clearing opener"),
    (r"\bit is worth noting(?: that)?\b", "Delete throat-clearing opener"),
    (r"\bimportantly,\s", "Drop 'Importantly,' and state the fact"),
    (r"\bnotably,\s", "Drop 'Notably,' and state the fact"),
    (r"\bin today(?:'|’)s fast[- ]paced world\b", "Delete essay cliché opener"),
    (r"\bin the realm of\b", "Delete filler phrase 'in the realm of'"),
    (r"\blet(?:'|’)s dive in(?:to)?\b", "Delete chatbot opener 'Let's dive in'"),
    (r"\blet(?:'|’)s explore\b", "Replace with direct heading or instruction"),
    (r"\bneedless to say\b", "Delete 'Needless to say'"),
    (r"\bin conclusion\b", "Delete hollow transition 'In conclusion'"),
    (r"\bto summarize\b", "Use a concrete summary heading or bullet list"),
    (r"\bhope this helps\b", "Delete chatbot sign-off"),
    (r"\bfeel free to ask\b", "Delete chatbot sign-off"),
    (r"\bmoving forward\b", "Replace with concrete next step or owner"),
    (r"\bat the end of the day\b", "Delete cliché filler"),
    (r"\bit goes without saying\b", "Delete filler opener"),
    (r"\bwhen it comes to\b", "Tighten phrasing (e.g., 'For <X>,' or direct subject)"),
    (r"\bserves as a\b", "Replace 'serves as a' with 'is a'"),
    (r"\bplays a (?:crucial|key|vital|pivotal) role\b", "Describe exact responsibility instead"),
    (r"\ba wide range of\b", "List the concrete items or count"),
]

BINARY_CONTRAST_PATTERNS: List[Tuple[str, str]] = [
    (r"\b(?:это|он|она|оно)?\s*не просто\b[^.!?\n]{1,90}\bа\s+(?:целый|настоящ|фундаментальн|ключев|важн)", "Уберите бинарный контраст «не просто X, а Y»"),
    (r"\bне только\b[^.!?\n]{1,90}\bно и\b", "Сократите бинарный контраст «не только A, но и B» до прямого факта"),
    (r"\bit(?:'|’)s not just\b[^.!?\n]{1,80}\bit(?:'|’)s\b", "Remove binary contrast 'not just X, it's Y'"),
    (r"\bnot just\b[^.!?\n]{1,80}\bbut\b", "State the core point directly without 'not just X, but Y'"),
    (r"\bnot only\b[^.!?\n]{1,80}\bbut also\b", "Simplify 'not only A, but also B' into a direct list"),
]

WEASEL_PATTERNS_RU: List[Tuple[str, str]] = [
    (r"\bбыстро работает\b|\bработает быстро\b|\bмолниеносн\w+\b", "Замените на измеримую задержку (например, p95 <= 120 мс)"),
    (r"\bвысок\w+ производительност\w+\b", "Укажите целевой RPS, latency или throughput"),
    (r"\bмаксимально эффективн\w+\b", "Замените на конкретную метрику или алгоритм"),
    (r"\bоптимальным образом\b|\bоптимальн\w+ производительност\w+\b", "Укажите измеримый порог или сложность O(...)"),
    (r"\bинтуитивно понятн\w+\b", "Опишите конкретный UX-сценарий (число шагов, подсказки)"),
    (r"\bнад[её]жн\w+ и масштабируем\w+\b", "Укажите SLA, retry/circuit-breaker или лимит нагрузки"),
    (r"\bзначительно ускор\w+\b|\bсущественно улучш\w+\b", "Укажите точный прирост в % или мс (или TODO(metric):)"),
]

WEASEL_PATTERNS_EN: List[Tuple[str, str]] = [
    (r"\bblazingly fast\b|\blightning[- ]fast\b", "Replace hype with concrete latency target (ms/p95)"),
    (r"\bhigh performance\b|\boptimal performance\b", "Specify target RPS, latency, or memory cap"),
    (r"\bhighly scalable\b", "Specify horizontal scaling unit or target throughput"),
    (r"\buser[- ]friendly\b|\bintuitive ui\b", "Specify concrete UX steps, states, or WCAG level"),
    (r"\bsignificantly faster\b|\bdramatically improves\b", "Provide measured delta (% or ms) or TODO(metric):"),
]

METRIC_EVIDENCE_RE = re.compile(
    r"(?:\d|TODO\(metric\)|\b(?:ms|мс|rps|sla|slo|p50|p95|p99|kb|mb|gb|кб|мб|гб|sec|сек|min|мин|o\(|http\s*\d{3})\b|%)",
    re.IGNORECASE,
)

HOLLOW_CONCLUSION_RE = re.compile(
    r"^(?:таким образом|в заключение|в итоге|подводя итог|вс[её] это позволяет|"
    r"in conclusion|to summarize|overall,\s+this|ultimately,\s+this|hope this helps)\b",
    re.IGNORECASE,
)

PLACEHOLDER_RE = re.compile(
    r"(?:\bTBD\b|\bTODO\b(?!\(metric\))"
    r"|\[Кратко\s+опишите[^\]]*\]|\[Укажите\s+[^\]]*\]|\[Название\s+[^\]]*\]"
    r"|\[Brief\s+[^\]]*\]|\[Specify\s+[^\]]*\]|\[Feature\s+ID[^\]]*\])",
    re.IGNORECASE,
)

DECORATIVE_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF]"
)

PROTECTED_LINE_DASH_RE = re.compile(
    r"(?:file:///|\[ADDED\]|\[MODIFIED\]|\[REMOVED\]|\]\([^\)]+\)\s*[—–]|^\s*[-*]\s+\*\*[^*]+\*\*)",
    re.IGNORECASE,
)

WEASEL_ACTIVE_PROFILES: Set[str] = {
    "purpose", "prd", "spec", "walkthrough", "epic", "subtask_spec", "readme", "generic",
}
BOLD_WALL_SKIP_PROFILES: Set[str] = {
    "task", "spec", "adr", "epic", "subtask_spec",
}
