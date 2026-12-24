#!/usr/bin/env python3
"""
check_doc_slop.py - Deterministic anti-slop & technical documentation linter (RU/EN).
Detects AI calques, канцелярит, LLM buzzwords, binary contrasts, unmeasured weasel words,
and structural slop while respecting a Protect-List for code, URLs, Mermaid, and specs.
"""

import argparse
import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_MODE = "advisory"
DEFAULT_MAX_SCORE = 25
DEFAULT_DOC_SIZE_BUDGETS: Dict[str, int] = {
    "purpose": 8192,
    "prd": 18432,
    "task": 8192,
    "walkthrough": 8192,
    "subtask_spec": 12288,
    "epic": 24576,
}

CATEGORY_WEIGHTS = {
    "ru_calque": 5,
    "ru_bureaucracy": 4,
    "en_buzzword": 5,
    "en_filler": 5,
    "binary_contrast": 6,
    "weasel_words": 3,
}

# --- Curated Lexical & Structural Pattern Banks (120+ patterns) ---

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
    r"(?:\bTBD\b|\bTODO\b(?!\(metric\))|\[Кратко\s+опишите[^\]]*\]|\[Укажите\s+[^\]]*\]|\[Название\s+[^\]]*\])",
    re.IGNORECASE,
)

DECORATIVE_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF]"
)

PROTECTED_LINE_DASH_RE = re.compile(
    r"(?:file:///|\[ADDED\]|\[MODIFIED\]|\[REMOVED\]|\]\([^\)]+\)\s*[—–]|^\s*[-*]\s+\*\*[^*]+\*\*)",
    re.IGNORECASE,
)

WEASEL_ACTIVE_PROFILES = {"purpose", "prd", "spec", "walkthrough", "epic", "subtask_spec", "readme", "generic"}
BOLD_WALL_SKIP_PROFILES = {"task", "spec", "adr", "epic", "subtask_spec"}


def load_anti_slop_config(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Read documentation.anti_slop settings from config.yml with safe defaults."""
    cfg_out = {"mode": DEFAULT_MODE, "max_score": DEFAULT_MAX_SCORE}
    try:
        from ngpowers.core.config import load_config
        cfg = load_config(project_root) if project_root else load_config()
        doc_cfg = cfg.get("documentation", {}) if isinstance(cfg, dict) else {}
        anti = doc_cfg.get("anti_slop", {}) if isinstance(doc_cfg, dict) else {}
        if isinstance(anti, dict):
            raw_mode = anti.get("mode", DEFAULT_MODE)
            if raw_mode is False:
                mode = "off"
            elif raw_mode is True:
                mode = DEFAULT_MODE
            else:
                mode = str(raw_mode).strip().lower()
            if mode in ("off", "advisory", "strict"):
                cfg_out["mode"] = mode
            if "max_score" in anti and anti["max_score"] is not None:
                cfg_out["max_score"] = max(0, int(anti["max_score"]))
    except Exception:
        pass
    return cfg_out


def load_doc_size_budget_config(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Read documentation.size_budgets settings from config.yml with safe defaults."""
    cfg_out: Dict[str, Any] = {"mode": DEFAULT_MODE, "limits": dict(DEFAULT_DOC_SIZE_BUDGETS)}
    try:
        from ngpowers.core.config import load_config
        cfg = load_config(project_root) if project_root else load_config()
        doc_cfg = cfg.get("documentation", {}) if isinstance(cfg, dict) else {}
        budgets = doc_cfg.get("size_budgets", {}) if isinstance(doc_cfg, dict) else {}
        if isinstance(budgets, dict):
            raw_mode = budgets.get("mode", DEFAULT_MODE)
            if raw_mode is False:
                mode = "off"
            elif raw_mode is True:
                mode = DEFAULT_MODE
            else:
                mode = str(raw_mode).strip().lower()
            if mode in ("off", "advisory", "strict"):
                cfg_out["mode"] = mode
            for prof_key, default_limit in DEFAULT_DOC_SIZE_BUDGETS.items():
                cfg_key = f"{prof_key}_max_bytes"
                if cfg_key in budgets and budgets[cfg_key] is not None:
                    cfg_out["limits"][prof_key] = max(0, int(budgets[cfg_key]))
    except Exception:
        pass
    return cfg_out


def evaluate_doc_size_budget(
    file_path: str,
    profile: str,
    project_root: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """Evaluate artifact byte size against documentation.size_budgets.

    Returns (meta_dict, advisory_warnings, strict_blocking_issues).
    """
    cfg = load_doc_size_budget_config(project_root)
    mode = cfg["mode"]
    max_bytes = int(cfg["limits"].get(profile, 0))

    if not file_path or not os.path.isfile(file_path):
        return {
            "doc_bytes": 0,
            "doc_budget_bytes": max_bytes,
            "doc_budget_mode": mode,
            "doc_budget_exceeded": False,
        }, [], []

    try:
        doc_bytes = int(os.path.getsize(file_path))
    except OSError:
        doc_bytes = 0

    if mode == "off" or max_bytes <= 0:
        return {
            "doc_bytes": doc_bytes,
            "doc_budget_bytes": max_bytes,
            "doc_budget_mode": mode,
            "doc_budget_exceeded": False,
        }, [], []

    exceeded = doc_bytes > max_bytes
    meta = {
        "doc_bytes": doc_bytes,
        "doc_budget_bytes": max_bytes,
        "doc_budget_mode": mode,
        "doc_budget_exceeded": exceeded,
    }
    if not exceeded:
        return meta, [], []

    msg = (
        f"Doc size budget {mode}: {os.path.basename(file_path)} is {doc_bytes} B "
        f"(limit {max_bytes} B for '{profile}'); trim duplicated prose and reference Ground Truth files/specs."
    )
    if mode == "strict":
        return meta, [], [msg]
    return meta, [msg], []


def detect_profile(file_path: str) -> str:
    """Infer NGPowers artifact profile from file path/basename."""
    norm = file_path.replace("\\", "/").lower()
    base = os.path.basename(norm)
    if base in ("purpose.md", "intent_lite.md"):
        return "purpose"
    if base == "prd.md":
        return "prd"
    if base == "task.md":
        return "task"
    if base == "walkthrough.md":
        return "walkthrough"
    if base in ("service_spec.md", "frontend_spec.md", "workspace_master_spec.md") or base.endswith(".spec.md"):
        return "spec"
    if base == "epic_decomposition.md":
        return "epic"
    if base == "subtask_spec.md" or (
        base.endswith(".md")
        and ("/epics/" in norm or norm.startswith("epics/"))
        and "/tasks/" in norm
    ):
        return "subtask_spec"
    if base == "postmortem.md":
        return "postmortem"
    if base == "micro_adr.md" or "adr" in base:
        return "adr"
    if base == "skill.md":
        return "skill"
    if base in ("readme.md", "readme.ru.md"):
        return "readme"
    return "generic"


def mask_protected_spans(raw_lines: List[str]) -> Tuple[List[str], List[bool]]:
    """
    Mask YAML frontmatter, fenced code blocks, inline code, URLs, alert tags,
    and table divider rows while preserving 1:1 line alignment.
    Returns (masked_lines, is_prose_line_flags).
    """
    masked: List[str] = []
    is_prose: List[bool] = []
    n = len(raw_lines)
    idx = 0

    # 1. YAML frontmatter at top of file
    if n > 0 and raw_lines[0].strip() == "---":
        end_fm = -1
        for j in range(1, min(n, 80)):
            if raw_lines[j].strip() == "---":
                end_fm = j
                break
        if end_fm != -1:
            while idx <= end_fm:
                masked.append("")
                is_prose.append(False)
                idx += 1

    in_fence = False
    fence_char = ""
    while idx < n:
        line = raw_lines[idx]
        stripped = line.strip()

        # Fenced code / Mermaid blocks
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
                masked.append("")
                is_prose.append(False)
                idx += 1
                continue
            elif marker == fence_char and stripped == fence_match.group(1):
                in_fence = False
                fence_char = ""
                masked.append("")
                is_prose.append(False)
                idx += 1
                continue

        if in_fence:
            masked.append("")
            is_prose.append(False)
            idx += 1
            continue

        # Table alignment rows or horizontal rules
        if re.match(r"^\|[\s:\-\|]+\|\s*$", stripped) or re.match(r"^(?:-{3,}|\*{3,}|_{3,})\s*$", stripped):
            masked.append("")
            is_prose.append(False)
            idx += 1
            continue

        # GitHub alert markers (> [!NOTE], > [!IMPORTANT], etc.)
        cleaned = re.sub(r"^>\s*\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION|CRITICAL)\]\s*$", "", line, flags=re.IGNORECASE)
        # Inline code spans
        cleaned = re.sub(r"`[^`\n]+`", " ", cleaned)
        # Markdown links: keep link label, strip URL
        cleaned = re.sub(r"\[([^\]]+)\]\((?:file:///|https?://|mailto:|#)[^\)]+\)", r"\1", cleaned)
        # Bare URLs
        cleaned = re.sub(r"(?:file:///|https?://)\S+", " ", cleaned)

        masked.append(cleaned)
        is_prose.append(bool(cleaned.strip()))
        idx += 1

    return masked, is_prose


def detect_language(masked_lines: List[str]) -> str:
    """Detect whether masked prose is predominantly 'ru', 'en', or 'mixed'."""
    text = " ".join(masked_lines)
    ru_chars = len(re.findall(r"[а-яА-ЯёЁ]", text))
    en_chars = len(re.findall(r"[a-zA-Z]", text))
    total = ru_chars + en_chars
    if total == 0:
        return "en"
    ru_ratio = ru_chars / total
    en_ratio = en_chars / total
    if ru_ratio >= 0.70:
        return "ru"
    if en_ratio >= 0.75:
        return "en"
    return "mixed"


def _add_finding(
    findings: List[Dict[str, Any]],
    line_num: int,
    category: str,
    match_text: str,
    suggestion: str,
    weight: int,
) -> None:
    findings.append({
        "line": line_num,
        "category": category,
        "match": match_text.strip()[:100],
        "suggestion": suggestion,
        "weight": weight,
    })


def _scan_regex_bank(
    masked_lines: List[str],
    raw_lines: List[str],
    patterns: List[Tuple[str, str]],
    category: str,
    weight: int,
    findings: List[Dict[str, Any]],
    require_no_metric_on_line: bool = False,
) -> None:
    for line_idx, line in enumerate(masked_lines, 1):
        if not line.strip():
            continue
        if require_no_metric_on_line and METRIC_EVIDENCE_RE.search(raw_lines[line_idx - 1]):
            continue
        for pat, hint in patterns:
            for m in re.finditer(pat, line, re.IGNORECASE):
                _add_finding(findings, line_idx, category, m.group(0), hint, weight)


def _extract_prose_sentences(masked_lines: List[str]) -> List[Tuple[int, List[str]]]:
    """Extract sentences from prose paragraphs (skipping headings, bullets, and tables)."""
    paragraphs: List[Tuple[int, str]] = []
    buf: List[str] = []
    start_line = 1
    for i, line in enumerate(masked_lines, 1):
        s = line.strip()
        is_structural = (
            not s
            or s.startswith("#")
            or s.startswith("|")
            or re.match(r"^(?:[-*+]|\d+\.)\s+", s) is not None
            or s.startswith(">")
        )
        if is_structural:
            if buf:
                paragraphs.append((start_line, " ".join(buf)))
                buf = []
            continue
        if not buf:
            start_line = i
        buf.append(s)
    if buf:
        paragraphs.append((start_line, " ".join(buf)))

    sentences: List[Tuple[int, List[str]]] = []
    for p_line, p_text in paragraphs:
        for chunk in re.split(r"(?<=[.!?])\s+", p_text):
            words = re.findall(r"[A-Za-zА-Яа-яЁё0-9_-]+", chunk)
            if len(words) >= 3:
                sentences.append((p_line, words))
    return sentences


def _scan_structural_slop(
    raw_lines: List[str],
    masked_lines: List[str],
    lang: str,
    profile: str,
    findings: List[Dict[str, Any]],
) -> None:
    # 1. Decorative emojis in headings or list bullets (capped at 15 pts)
    emoji_pts = 0
    for i, line in enumerate(masked_lines, 1):
        s = line.strip()
        if not s or s.startswith("|"):
            continue
        if s.startswith("#") or re.match(r"^(?:[-*+]\s+(?!\[[ xX/]\])|\d+\.\s+)", s):
            emojis = DECORATIVE_EMOJI_RE.findall(s)
            if emojis and emoji_pts < 15:
                pts = min(3, 15 - emoji_pts)
                emoji_pts += pts
                _add_finding(
                    findings,
                    i,
                    "structural_slop",
                    "".join(emojis),
                    "Уберите декоративные эмодзи из заголовков и списков" if lang != "en" else "Remove decorative emoji from headings/lists",
                    pts,
                )

    # 2. Prose em-dash overuse (excluding structured file:/// / Delta Spec / bold-metadata lines)
    prose_words = 0
    prose_dashes = 0
    first_dash_line = 0
    for i, line in enumerate(masked_lines, 1):
        raw_line = raw_lines[i - 1]
        if not line.strip() or PROTECTED_LINE_DASH_RE.search(raw_line) or line.strip().startswith("|"):
            continue
        prose_words += len(re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", line))
        dash_cnt = line.count("—")
        if dash_cnt > 0:
            prose_dashes += dash_cnt
            if first_dash_line == 0:
                first_dash_line = i
    if prose_dashes >= 4 and prose_words > 0 and (prose_dashes * 100.0 / prose_words) > 3.0:
        _add_finding(
            findings,
            first_dash_line,
            "structural_slop",
            f"{prose_dashes} em-dashes in {prose_words} words",
            "Сократите частоту длинных тире в обычной прозе",
            8,
        )

    # 3. Bold-lead bullet wall (>= 7 consecutive '- **X:**' items)
    if profile not in BOLD_WALL_SKIP_PROFILES:
        run_len = 0
        run_start = 0
        for i, line in enumerate(raw_lines, 1):
            if re.match(r"^\s*[-*]\s+\*\*[^*]{2,50}:\*\*", line):
                if run_len == 0:
                    run_start = i
                run_len += 1
            elif line.strip():
                if run_len >= 7:
                    _add_finding(
                        findings,
                        run_start,
                        "structural_slop",
                        f"{run_len} consecutive bold-lead bullets",
                        "Сверните длинный список «**Ключ:**» в таблицу или краткий абзац",
                        6,
                    )
                run_len = 0
        if run_len >= 7:
            _add_finding(
                findings,
                run_start,
                "structural_slop",
                f"{run_len} consecutive bold-lead bullets",
                "Сверните длинный список «**Ключ:**» в таблицу или краткий абзац",
                6,
            )

    # 4. Hollow closing cliché on last non-empty prose line
    for i in range(len(masked_lines) - 1, -1, -1):
        s = masked_lines[i].strip()
        if not s or s.startswith("#") or s.startswith("|"):
            continue
        if HOLLOW_CONCLUSION_RE.search(s):
            _add_finding(
                findings,
                i + 1,
                "structural_slop",
                s[:60],
                "Удалите шаблонную итоговую фразу; завершите фактом или следующим шагом",
                6,
            )
        break

    # 5 & 6. Overlong sentences and flat sentence burstiness
    sentences = _extract_prose_sentences(masked_lines)
    max_words = 45 if lang == "en" else 40
    long_pts = 0
    lengths: List[int] = []
    for s_line, words in sentences:
        wlen = len(words)
        lengths.append(wlen)
        if wlen > max_words and long_pts < 9:
            pts = min(3, 9 - long_pts)
            long_pts += pts
            _add_finding(
                findings,
                s_line,
                "structural_slop",
                f"{wlen}-word sentence",
                f"Разбейте предложение длиннее {max_words} слов на 2–3 коротких",
                pts,
            )

    if len(lengths) >= 6:
        mean_len = sum(lengths) / len(lengths)
        variance = sum((x - mean_len) ** 2 for x in lengths) / len(lengths)
        std_dev = math.sqrt(variance)
        if std_dev < 2.5:
            _add_finding(
                findings,
                sentences[0][0],
                "structural_slop",
                f"flat sentence rhythm (std_dev={std_dev:.2f})",
                "Чередуйте короткие (6–12 слов) и средние предложения для естественного ритма",
                6,
            )

    # 7. Unfilled template placeholders (TODO/TBD)
    ph_pts = 0
    for i, line in enumerate(masked_lines, 1):
        if not line.strip():
            continue
        for m in PLACEHOLDER_RE.finditer(line):
            if ph_pts < 15:
                pts = min(5, 15 - ph_pts)
                ph_pts += pts
                _add_finding(
                    findings,
                    i,
                    "structural_slop",
                    m.group(0),
                    "Заполните или удалите незавершённый плейсхолдер",
                    pts,
                )


def _compute_slop_score(findings: List[Dict[str, Any]], total_prose_words: int) -> int:
    lexical_pts = sum(f["weight"] for f in findings if f["category"] != "structural_slop")
    structural_pts = sum(f["weight"] for f in findings if f["category"] == "structural_slop")

    # Gentle length normalization only for large docs (> 1500 words) so long clean specs aren't penalized
    if total_prose_words > 1500:
        scale = 1500.0 / float(total_prose_words)
        lexical_pts = int(round(lexical_pts * scale))

    return min(100, lexical_pts + structural_pts)


def _grade_for_score(score: int) -> str:
    if score <= 15:
        return "clean"
    if score <= 25:
        return "advisory"
    if score <= 50:
        return "rewrite_recommended"
    return "heavy_slop"


def check_doc_slop(
    file_path: str,
    lang: str = "auto",
    profile: str = "auto",
    mode: str = DEFAULT_MODE,
    max_score: int = DEFAULT_MAX_SCORE,
    project_root: Optional[str] = None,
    check_size_budget: bool = True,
) -> Dict[str, Any]:
    """Analyze a Markdown/text document for AI slop and return structured scoring results."""
    if not file_path or not os.path.isfile(file_path):
        return {
            "status": "error",
            "passed": False,
            "file": file_path,
            "message": f"File not found: {file_path}",
            "slop_score": 0,
            "grade": "error",
            "findings_count": 0,
            "summary_by_category": {},
            "findings": [],
            "warnings": [],
        }

    try:
        with open(file_path, "rb") as fb:
            raw_bytes = fb.read()
        if b"\x00" in raw_bytes[:4096]:
            return {
                "status": "error",
                "passed": False,
                "file": file_path,
                "message": f"Binary file cannot be checked as text: {file_path}",
                "slop_score": 0,
                "grade": "error",
                "findings_count": 0,
                "summary_by_category": {},
                "findings": [],
                "warnings": [],
            }
        text = raw_bytes.decode("utf-8", errors="replace")
    except OSError as exc:
        return {
            "status": "error",
            "passed": False,
            "file": file_path,
            "message": f"Failed to read file {file_path}: {exc}",
            "slop_score": 0,
            "grade": "error",
            "findings_count": 0,
            "summary_by_category": {},
            "findings": [],
            "warnings": [],
        }

    if not text.strip():
        return {
            "status": "error",
            "passed": False,
            "file": file_path,
            "message": f"File is empty: {file_path}",
            "slop_score": 0,
            "grade": "error",
            "findings_count": 0,
            "summary_by_category": {},
            "findings": [],
            "warnings": [],
        }

    raw_lines = text.splitlines()
    masked_lines, _ = mask_protected_spans(raw_lines)
    detected_lang = detect_language(masked_lines) if lang == "auto" else lang
    detected_profile = detect_profile(file_path) if profile == "auto" else profile

    findings: List[Dict[str, Any]] = []
    if detected_lang in ("ru", "mixed"):
        _scan_regex_bank(masked_lines, raw_lines, RU_CALQUE_PATTERNS, "ru_calque", CATEGORY_WEIGHTS["ru_calque"], findings)
        _scan_regex_bank(masked_lines, raw_lines, RU_BUREAUCRACY_PATTERNS, "ru_bureaucracy", CATEGORY_WEIGHTS["ru_bureaucracy"], findings)
    if detected_lang in ("en", "mixed"):
        _scan_regex_bank(masked_lines, raw_lines, EN_BUZZWORD_PATTERNS, "en_buzzword", CATEGORY_WEIGHTS["en_buzzword"], findings)
        _scan_regex_bank(masked_lines, raw_lines, EN_FILLER_PATTERNS, "en_filler", CATEGORY_WEIGHTS["en_filler"], findings)

    _scan_regex_bank(masked_lines, raw_lines, BINARY_CONTRAST_PATTERNS, "binary_contrast", CATEGORY_WEIGHTS["binary_contrast"], findings)

    if detected_profile in WEASEL_ACTIVE_PROFILES:
        if detected_lang in ("ru", "mixed"):
            _scan_regex_bank(
                masked_lines, raw_lines, WEASEL_PATTERNS_RU, "weasel_words",
                CATEGORY_WEIGHTS["weasel_words"], findings, require_no_metric_on_line=True,
            )
        if detected_lang in ("en", "mixed"):
            _scan_regex_bank(
                masked_lines, raw_lines, WEASEL_PATTERNS_EN, "weasel_words",
                CATEGORY_WEIGHTS["weasel_words"], findings, require_no_metric_on_line=True,
            )

    _scan_structural_slop(raw_lines, masked_lines, detected_lang, detected_profile, findings)
    findings.sort(key=lambda x: (x["line"], -x["weight"]))

    total_prose_words = sum(len(re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", ln)) for ln in masked_lines)
    slop_score = _compute_slop_score(findings, total_prose_words)
    grade = _grade_for_score(slop_score)

    summary_by_category: Dict[str, int] = {}
    for f in findings:
        cat = f["category"]
        summary_by_category[cat] = summary_by_category.get(cat, 0) + 1

    norm_mode = (mode or DEFAULT_MODE).lower()
    exceeded = slop_score > max_score
    passed = True if norm_mode in ("off", "advisory") else (not exceeded)

    warnings: List[str] = []
    if norm_mode != "off" and exceeded:
        top_preview = "; ".join(f"L{f['line']}:{f['category']}({f['match']})" for f in findings[:3])
        warnings.append(
            f"Anti-slop {norm_mode}: {os.path.basename(file_path)} scored {slop_score}/100 "
            f"(grade={grade}, max={max_score}). Top: {top_preview}"
        )

    result: Dict[str, Any] = {
        "status": "success" if passed else "blocked",
        "passed": passed,
        "file": file_path,
        "language": detected_lang,
        "profile": detected_profile,
        "mode": norm_mode,
        "max_score": max_score,
        "slop_score": slop_score,
        "grade": grade,
        "prose_words": total_prose_words,
        "findings_count": len(findings),
        "summary_by_category": summary_by_category,
        "findings": findings,
        "warnings": warnings,
    }
    if check_size_budget and detected_profile in DEFAULT_DOC_SIZE_BUDGETS:
        budget_meta, budget_warnings, budget_errors = evaluate_doc_size_budget(
            file_path, detected_profile, project_root=project_root
        )
        result.update(budget_meta)
        result["warnings"].extend(budget_warnings)
        result["warnings"].extend(budget_errors)
        if budget_errors:
            result["passed"] = False
            result["status"] = "blocked"
    return result


def evaluate_doc_slop(
    file_path: str,
    profile: str,
    project_root: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """
    Evaluate a document for phase validators using project documentation.anti_slop config.
    Returns (meta_dict, advisory_warnings, strict_blocking_issues).
    """
    cfg = load_anti_slop_config(project_root)
    mode = cfg["mode"]
    max_score = cfg["max_score"]
    if mode == "off":
        return {"slop_score": 0, "slop_grade": "off", "slop_mode": "off"}, [], []

    res = check_doc_slop(file_path, profile=profile, mode=mode, max_score=max_score, check_size_budget=False)
    meta = {
        "slop_score": res.get("slop_score", 0),
        "slop_grade": res.get("grade", "unknown"),
        "slop_mode": mode,
    }
    if res.get("status") == "error":
        return meta, [], []
    warnings = list(res.get("warnings") or [])
    if mode == "strict" and not res.get("passed", True):
        return meta, [], warnings
    return meta, warnings, []


def _collect_markdown_files(dir_path: str) -> List[str]:
    targets: List[str] = []
    for root, dirs, files in os.walk(dir_path):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv", "__pycache__", ".ngpowers")]
        for fname in sorted(files):
            if fname.lower().endswith(".md"):
                targets.append(os.path.join(root, fname))
    return targets


def _format_human_report(res: Dict[str, Any]) -> str:
    if res.get("status") == "error":
        return f"[ERROR] {res.get('message')}"
    lines = [
        f"[{res['grade'].upper()}] {res['file']} — slop_score={res['slop_score']}/100 "
        f"(lang={res['language']}, profile={res['profile']}, mode={res['mode']}, max={res['max_score']})"
    ]
    if res["findings"]:
        for f in res["findings"][:12]:
            lines.append(f"  L{f['line']} [{f['category']}] '{f['match']}' -> {f['suggestion']}")
        if len(res["findings"]) > 12:
            lines.append(f"  ... and {len(res['findings']) - 12} more finding(s)")
    else:
        lines.append("  No AI slop patterns detected.")
    if res.get("doc_budget_exceeded"):
        lines.append(
            f"  [SIZE BUDGET {res.get('doc_budget_mode', 'advisory').upper()}] "
            f"{res.get('doc_bytes', 0)} B > {res.get('doc_budget_bytes', 0)} B limit for '{res['profile']}'"
        )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="NGPowers Anti-Slop & Documentation Craft Linter")
    parser.add_argument("paths", nargs="*", default=[], help="Optional positional markdown file(s) or directory path(s)")
    parser.add_argument("--file", action="append", default=[], help="Target markdown/text file (repeatable)")
    parser.add_argument("--dir", default=None, help="Directory to scan recursively for *.md files")
    parser.add_argument("--lang", choices=["auto", "ru", "en", "mixed"], default="auto", help="Language override")
    parser.add_argument("--profile", default="auto", help="Artifact profile override")
    parser.add_argument("--mode", choices=["off", "advisory", "strict"], default=None, help="Check mode")
    parser.add_argument("--max-score", type=int, default=None, help="Maximum allowed slop score")
    parser.add_argument("--parity", action="store_true", help="Audit 1-to-1 EN/RU bilingual documentation parity across README and docs/")
    parser.add_argument("--project-root", default=None, help="Repository root for --parity audit")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args()

    if args.parity:
        from ngpowers.specs import doc_parity
        parity_rep = doc_parity.audit_bilingual_docs(project_root=args.project_root, run_slop_check=(args.mode != "off"))
        if args.json:
            print(json.dumps(parity_rep, indent=2, ensure_ascii=False))
        else:
            print(doc_parity._format_human_parity(parity_rep))
        sys.exit(0 if parity_rep.get("passed") else 1)

    cfg = load_anti_slop_config()
    mode = args.mode or cfg["mode"]
    max_score = args.max_score if args.max_score is not None else cfg["max_score"]

    targets: List[str] = []
    for p in args.paths:
        if os.path.isdir(p):
            targets.extend(_collect_markdown_files(p))
        else:
            targets.append(p)
    targets.extend(args.file)
    if args.dir:
        if not os.path.isdir(args.dir):
            msg = {"status": "error", "passed": False, "message": f"Directory not found: {args.dir}"}
            print(json.dumps(msg, indent=2, ensure_ascii=False) if args.json else msg["message"])
            sys.exit(1)
        targets.extend(_collect_markdown_files(args.dir))

    if not targets:
        msg = {"status": "error", "passed": False, "message": "Provide positional path(s), --file, or --dir to check."}
        print(json.dumps(msg, indent=2, ensure_ascii=False) if args.json else msg["message"])
        sys.exit(1)

    results = [
        check_doc_slop(t, lang=args.lang, profile=args.profile, mode=mode, max_score=max_score, project_root=args.project_root)
        for t in targets
    ]
    all_passed = all(r.get("passed", False) for r in results)

    if args.json:
        payload: Any = results[0] if len(results) == 1 else {
            "status": "success" if all_passed else "blocked",
            "passed": all_passed,
            "files_checked": len(results),
            "results": results,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for r in results:
            print(_format_human_report(r))

    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
