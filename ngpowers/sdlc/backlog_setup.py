#!/usr/bin/env python3
"""Product discovery markdown export and zero-friction bootstrap/template-pack rendering."""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ngpowers.core.config import (
    dump_project_config_yaml,
    ensure_within_root,
    get_observability_config,
    get_product_config,
    get_project_root,
    load_config,
    resolve_config_path,
    resolve_project_language,
    resolve_template_pack_name,
)
from ngpowers.core.template_packs import resolve_template_pack
from ngpowers.observability.registry import EXTERNAL_CONNECTORS
from ngpowers.ops.observability_connectors import detect_observability_hints
from ngpowers.sdlc.backlog_workflow import list_opportunities, prioritize_backlog


def export_product_markdown(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Exports human-readable backlog.md and opportunity_tree.md from state.db."""
    root = os.path.abspath(project_root or get_project_root())
    lang = resolve_project_language(root)
    prod_cfg = get_product_config(root)
    prio = prioritize_backlog(include_promoted=True, project_root=root, db_path=db_path)
    opps = list_opportunities(status="all", project_root=root, db_path=db_path)["opportunities"]

    backlog_rel = str(prod_cfg.get("backlog_file") or "docs/product/backlog.md")
    ost_rel = str(prod_cfg.get("ost_file") or "docs/product/opportunity_tree.md")
    backlog_abs = ensure_within_root(root, backlog_rel, label="backlog_file")
    ost_abs = ensure_within_root(root, ost_rel, label="ost_file")
    os.makedirs(os.path.dirname(backlog_abs), exist_ok=True)
    os.makedirs(os.path.dirname(ost_abs), exist_ok=True)

    if lang == "ru":
        bl_lines = [
            "# Продуктовый бэклог (Evidence-Based Backlog)",
            "",
            f"* **Модель скоринга:** `{prio['scoring_model']}` | **Веса:** `{prio['weights']}`",
            f"* **Квадранты:** {prio['quadrant_summary']}",
            "",
            "| ID | Название | Сервис | Категория | Appetite | Квадрант | Composite | RICE | WSJF | Evidence | Статус |",
            "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    else:
        bl_lines = [
            "# Product Backlog (Evidence-Based)",
            "",
            f"* **Scoring Model:** `{prio['scoring_model']}` | **Weights:** `{prio['weights']}`",
            f"* **Quadrants:** {prio['quadrant_summary']}",
            "",
            "| ID | Title | Service | Category | Appetite | Quadrant | Composite | RICE | WSJF | Evidence | Status |",
            "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    for it in prio["ranked_backlog"]:
        ev_label = f"{it['evidence_count']}✅" if not it["unvalidated_hypothesis"] else "0⚠️"
        bl_lines.append(
            f"| `{it['item_id']}` | {it['title']} | `{it['service_id'] or 'core'}` | `{it['category']}` | "
            f"`{it['appetite']}` | `{it['quadrant']}` | **{it['composite_score']}** | {it['rice_score']} | "
            f"{it['wsjf_score']} | {ev_label} | `{it['status']}` |"
        )
    if prio["pruning_candidates"]:
        bl_lines.extend(["", "## Кандидаты на очистку (Pruning / Money Pits)" if lang == "ru" else "## Pruning Candidates (Money Pits)"])
        for p in prio["pruning_candidates"]:
            bl_lines.append(f"* `{p['item_id']}` — {p['title']}: {p['reason']}")

    with open(backlog_abs, "w", encoding="utf-8") as f:
        f.write("\n".join(bl_lines) + "\n")

    if lang == "ru":
        ost_lines = [
            "# Дерево возможностей (Opportunity Solution Tree — OST)",
            "",
            f"* **Всего возможностей:** {len(opps)}",
            "",
        ]
        for op in opps:
            ost_lines.extend([
                f"## [{op['opportunity_id']}] {op['title']}",
                f"* **Целевой Outcome:** {op['outcome_metric']}",
                f"* **Сервис / Сегмент:** `{op['service_id'] or 'core'}` / {op['target_segment'] or 'Все пользователи'}",
                f"* **Уверенность (Confidence):** `{op['confidence']}` | **Статус:** `{op['status']}`",
                f"* **Связанные сигналы:** {', '.join(f'`{s}`' for s in op['linked_signal_ids']) or '_нет_'}",
                f"* **Пробел в данных (`evidence_gap`):** {op['evidence_gap'] or '_нет_'}",
                "",
            ])
    else:
        ost_lines = [
            "# Opportunity Solution Tree (OST)",
            "",
            f"* **Total Opportunities:** {len(opps)}",
            "",
        ]
        for op in opps:
            ost_lines.extend([
                f"## [{op['opportunity_id']}] {op['title']}",
                f"* **Target Outcome:** {op['outcome_metric']}",
                f"* **Service / Segment:** `{op['service_id'] or 'core'}` / {op['target_segment'] or 'All users'}",
                f"* **Confidence:** `{op['confidence']}` | **Status:** `{op['status']}`",
                f"* **Linked Signals:** {', '.join(f'`{s}`' for s in op['linked_signal_ids']) or '_none_'}",
                f"* **Evidence Gap (`evidence_gap`):** {op['evidence_gap'] or '_none_'}",
                "",
            ])
    with open(ost_abs, "w", encoding="utf-8") as f:
        f.write("\n".join(ost_lines) + "\n")

    return {
        "backlog_file": backlog_rel,
        "ost_file": ost_rel,
        "backlog_count": len(prio["ranked_backlog"]),
        "opportunities_count": len(opps),
    }


def _load_product_context_template(project_root: str) -> Optional[str]:
    """Load `product_context.md` from the active template pack (project > global > builtin)."""
    try:
        pack_name = resolve_template_pack_name(project_root=project_root)
        resolved = resolve_template_pack(pack_name, project_root=project_root)
        tpl_path = (resolved.get("files") or {}).get("product_context.md")
        if tpl_path and os.path.isfile(tpl_path):
            with open(tpl_path, "r", encoding="utf-8") as fh:
                return fh.read()
    except Exception:
        return None
    return None


def _replace_section_body(markdown: str, heading_pattern: str, new_body_lines: List[str]) -> str:
    """Replace bullet/body lines of a matching H2 section while keeping the heading intact."""
    pat = re.compile(rf"(^##\s+[^\n]*(?:{heading_pattern})[^\n]*\n)(.*?)(?=\n##\s|\Z)", re.MULTILINE | re.DOTALL | re.IGNORECASE)
    body = "\n".join(new_body_lines).rstrip() + "\n"
    return pat.sub(lambda m: m.group(1) + body, markdown, count=1)


def _render_product_context_from_template(
    template_text: str,
    *,
    lang: str,
    proj_name: str,
    eff_owner: str,
    today: str,
    eff_nsm: str,
    eff_seg: str,
    ag_md: str,
    spec_links: List[str],
    sig_link: str,
) -> str:
    """Populate known EN/RU placeholders in a `product_context.md` template while preserving custom pack text."""
    value_prop = (
        f"Развитие продукта «{proj_name}» с фокусом на измеримую бизнес-ценность, качество и вовлечённость."
        if lang == "ru"
        else f"Evolve '{proj_name}' around measurable business value, quality, and engagement."
    )
    baseline_val = "Уточняется (Baseline → Target)" if lang == "ru" else "TBD"
    signals_label = "Локальные сигналы и фидбэк" if lang == "ru" else "Local Signals & Feedback"

    replacements = (
        ("[Product Name]", proj_name),
        ("[Название продукта]", proj_name),
        ("[Name / Role]", eff_owner),
        ("[Имя / Роль]", eff_owner),
        ("[YYYY-MM-DD]", today),
        ("[MVP / Growth / Scale / Optimization]", "Growth / Active"),
        ("[Core problem solved and for whom in 1-2 sentences]", value_prop),
        ("[Какую ключевую проблему и для кого решает продукт в 1–2 предложениях]", value_prop),
        ("[Primary value metric, e.g., Weekly Active Teams completing >= 3 workflows]", eff_nsm),
        ("[Главная метрика ценности, например: Weekly Active Teams completing >= 3 workflows]", eff_nsm),
        ("[Baseline -> Target]", baseline_val),
        ("[Baseline → Target]", baseline_val),
        ("[Segment 1]", eff_seg),
        ("[Сегмент 1]", eff_seg),
        ("[e.g., Activation Rate / Conversion]", eff_nsm),
        ("[Например: Activation Rate / Конверсия]", eff_nsm),
    )
    rendered = template_text
    for placeholder, val in replacements:
        rendered = rendered.replace(placeholder, val)

    # Replace Anti-Goals placeholder bullets only when template still has default placeholders
    if "[Exclusion 1" in rendered or "[Исключение 1" in rendered:
        rendered = _replace_section_body(rendered, r"Anti-Goals", ag_md.splitlines())

    # Always replace Capability Map links with verified repo-relative links (zero broken or file:/// links)
    rendered = _replace_section_body(
        rendered,
        r"Key Capability Map|Карта ключевых возможностей",
        [*spec_links, f"* [{signals_label}]({sig_link})"],
    )
    if not rendered.endswith("\n"):
        rendered += "\n"
    return rendered


def _render_fallback_product_context(
    *,
    lang: str,
    proj_name: str,
    eff_owner: str,
    today: str,
    eff_nsm: str,
    eff_seg: str,
    ag_md: str,
    spec_links: List[str],
    sig_link: str,
) -> str:
    """Minimal EN/RU fallback when no template pack file can be loaded."""
    if lang == "ru":
        return "\n".join([
            f"# Продуктовый контекст (Product Context): {proj_name}",
            "",
            f"* **Владелец продукта (Accountable Human):** {eff_owner}",
            f"* **Последнее обновление:** {today}",
            "* **Стадия продукта:** Growth / Active",
            "",
            "## 1. Миссия и North Star Metric",
            f"* **Ценностное предложение:** Развитие продукта «{proj_name}» с фокусом на измеримую бизнес-ценность, качество и вовлечённость.",
            f"* **North Star Metric (NSM):** {eff_nsm}",
            "* **Текущее значение → Цель квартала:** Уточняется (Baseline → Target)",
            "",
            "## 2. Целевые сегменты и Jobs-to-be-Done (JTBD)",
            "| Сегмент / Роль | Ключевая задача (JTBD) | Главная текущая боль | Критерий успеха пользователя |",
            "| :--- | :--- | :--- | :--- |",
            f"| {eff_seg} | Выполнять целевой сценарий быстро, предсказуемо и без ошибок | Уточняется из сигналов `docs/signals/`, метрик и AI-PSLC | Рост {eff_nsm} |",
            "",
            "## 3. Ключевые метрики продукта (Value, Engagement, Quality)",
            "| Ось | Метрика | Текущее значение | Цель | Источник / PromQL / Дашборд |",
            "| :--- | :--- | :--- | :--- | :--- |",
            f"| **Value** | {eff_nsm} | TBD | TBD | ClickHouse / PostHog / Prometheus / `docs/signals/` |",
            "| **Engagement** | Retention / Feature Adoption / UX Drop-off | TBD | TBD | PostHog / ClickHouse / `docs/signals/` |",
            "| **Quality / Reliability** | SLO Availability, p99 Latency, Error Rate | TBD | TBD | Prometheus / Grafana / OpenSearch / Sentry / AI-PSLC |",
            "",
            "## 4. Стратегические ставки текущего квартала (Strategic Bets)",
            f"1. **Ставка 1:** Уточняется фокус и ожидаемое влияние на {eff_nsm}.",
            "",
            "## 5. Жёсткие Anti-Goals (Чего продукт НЕ делает)",
            ag_md,
            "",
            "## 6. Карта ключевых возможностей (As-Is Links)",
            *spec_links,
            f"* [Локальные сигналы и фидбэк]({sig_link})",
            "",
        ])
    return "\n".join([
        f"# Product Context: {proj_name}",
        "",
        f"* **Product Owner (Accountable Human):** {eff_owner}",
        f"* **Last Updated:** {today}",
        "* **Product Stage:** Growth / Active",
        "",
        "## 1. Mission & North Star Metric",
        f"* **Value Proposition:** Evolve '{proj_name}' around measurable business value, quality, and engagement.",
        f"* **North Star Metric (NSM):** {eff_nsm}",
        "* **Baseline -> Quarterly Target:** TBD",
        "",
        "## 2. Target Segments & Jobs-to-be-Done (JTBD)",
        "| Segment / Role | Core Job (JTBD) | Current Pain | User Success Criterion |",
        "| :--- | :--- | :--- | :--- |",
        f"| {eff_seg} | Complete the core workflow quickly, predictably, and without errors | Refined from `docs/signals/`, metrics, and AI-PSLC | Improve {eff_nsm} |",
        "",
        "## 3. Core Product Metrics (Value, Engagement, Quality)",
        "| Axis | Metric | Current | Target | Source / PromQL / Dashboard |",
        "| :--- | :--- | :--- | :--- | :--- |",
        f"| **Value** | {eff_nsm} | TBD | TBD | ClickHouse / PostHog / Prometheus / `docs/signals/` |",
        "| **Engagement** | Retention / Feature Adoption / UX Drop-off | TBD | TBD | PostHog / ClickHouse / `docs/signals/` |",
        "| **Quality / Reliability** | SLO Availability, p99 Latency, Error Rate | TBD | TBD | Prometheus / Grafana / OpenSearch / Sentry / AI-PSLC |",
        "",
        "## 4. Current Quarter Strategic Bets",
        f"1. **Bet 1:** Define focus area and expected impact on {eff_nsm}.",
        "",
        "## 5. Hard Anti-Goals (What This Product Will NOT Do)",
        ag_md,
        "",
        "## 6. Key Capability Map (As-Is Links)",
        *spec_links,
        f"* [Local Signals & Feedback]({sig_link})",
        "",
    ])


def setup_product_and_observability(
    detect_only: bool = False,
    owner: str = "",
    product_name: str = "",
    north_star: str = "",
    target_segment: str = "",
    anti_goals: Optional[List[str]] = None,
    prometheus_url: str = "",
    grafana_url: str = "",
    grafana_token_env: str = "GRAFANA_API_TOKEN",
    loki_url: str = "",
    opensearch_url: str = "",
    sentry_url: str = "",
    clickhouse_url: str = "",
    alertmanager_url: str = "",
    datadog_site: str = "",
    posthog_url: str = "",
    zabbix_url: str = "",
    traces_url: str = "",
    skip_observability: bool = False,
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Zero-friction auto-bootstrap for Product Owner context and optional Observability connectors.
    - detect_only=True inspects readiness (product_context.md, observability config, auto-detected hints).
    - detect_only=False creates docs/product/product_context.md (from active template pack if missing),
      docs/signals/, and non-destructively saves chosen observability connectors into .ngpowers/config.yml.
    """
    import yaml

    root = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root)
    prod_cfg = get_product_config(root)
    obs_cfg = get_observability_config(root)

    ctx_rel = str(prod_cfg.get("context_file") or "docs/product/product_context.md")
    ctx_abs = ensure_within_root(root, ctx_rel, label="context_file")
    sig_rel = str(obs_cfg.get("signals_dir") or "docs/signals")
    sig_abs = ensure_within_root(root, sig_rel, label="signals_dir")

    ctx_exists = os.path.isfile(ctx_abs)
    obs_configured = bool(
        obs_cfg.get("configured")
        or any(
            isinstance(obs_cfg.get(cfg_key), dict) and obs_cfg[cfg_key].get("enabled")
            for cfg_key, _fn, _desc in EXTERNAL_CONNECTORS.values()
        )
    )
    hints = detect_observability_hints(root)

    if detect_only:
        return {
            "product_context_path": ctx_rel,
            "product_context_exists": ctx_exists,
            "signals_dir": sig_rel,
            "signals_dir_exists": os.path.isdir(sig_abs),
            "observability_configured": obs_configured,
            "detected_observability": hints,
            "needs_setup": (not ctx_exists) or (not obs_configured),
        }

    created_context = False
    if not ctx_exists:
        lang = resolve_project_language(root)
        os.makedirs(os.path.dirname(ctx_abs), exist_ok=True)
        proj_name = (product_name or (cfg.get("project") or {}).get("name") or os.path.basename(root) or "Product").strip()
        eff_owner = (owner or "Accountable Human").strip()
        eff_nsm = (north_star or "Weekly Active Users completing core scenario without errors").strip()
        eff_seg = (
            target_segment
            or ("Основные пользователи и операторы продукта" if lang == "ru" else "Primary product users and operators")
        ).strip()
        default_anti_goal = (
            "Не добавлять спекулятивный функционал без подтверждённых сигналов или явного экспериментального Appetite"
            if lang == "ru"
            else "Do not build speculative features without verified signals or an explicit experimental Appetite"
        )
        ag_list = [a.strip() for a in (anti_goals or []) if a and a.strip()] or [default_anti_goal]
        ag_md = "\n".join(f"* {a}" for a in ag_list)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        ctx_dir = os.path.dirname(ctx_abs)
        spec_links: List[str] = []
        for cand in ("SYSTEM_MAP.md", "service_spec.md", "frontend_spec.md"):
            cand_abs = os.path.join(root, cand)
            if os.path.isfile(cand_abs):
                rel_link = os.path.relpath(cand_abs, ctx_dir).replace("\\", "/")
                spec_links.append(f"* [{cand}]({rel_link})")
        if not spec_links:
            spec_links.append(
                "* Спецификация сервиса: `service_spec.md` (создаётся через `/ngpowers-bootstrap`)"
                if lang == "ru"
                else "* Service specification: `service_spec.md` (generated via `/ngpowers-bootstrap`)"
            )

        sig_link = os.path.relpath(sig_abs, ctx_dir).replace("\\", "/")
        if not sig_link.endswith("/"):
            sig_link += "/"

        template_text = _load_product_context_template(root)
        render_kwargs = {
            "lang": lang,
            "proj_name": proj_name,
            "eff_owner": eff_owner,
            "today": today,
            "eff_nsm": eff_nsm,
            "eff_seg": eff_seg,
            "ag_md": ag_md,
            "spec_links": spec_links,
            "sig_link": sig_link,
        }
        ctx_md = (
            _render_product_context_from_template(template_text, **render_kwargs)
            if template_text is not None
            else _render_fallback_product_context(**render_kwargs)
        )
        with open(ctx_abs, "w", encoding="utf-8") as f:
            f.write(ctx_md)
        created_context = True

    os.makedirs(sig_abs, exist_ok=True)

    cfg_path = resolve_config_path(root)
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    raw_cfg: Dict[str, Any] = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f) or {}
            if isinstance(loaded, dict):
                raw_cfg = loaded
        except Exception:
            raw_cfg = {}

    obs_sec = raw_cfg.setdefault("observability", {})
    obs_sec.setdefault("timeout_seconds", int(obs_cfg.get("timeout_seconds", 10) or 10))
    obs_sec.setdefault("signals_dir", sig_rel)
    if prometheus_url:
        p_sec = obs_sec.setdefault("prometheus", {})
        p_sec["enabled"] = True
        p_sec["url"] = prometheus_url.strip()
        p_sec.setdefault("queries", {})
    if grafana_url:
        g_sec = obs_sec.setdefault("grafana", {})
        g_sec["enabled"] = True
        g_sec["url"] = grafana_url.strip()
        g_sec["token_env"] = (grafana_token_env or "GRAFANA_API_TOKEN").strip()
        g_sec.setdefault("dashboard_uids", [])
    if loki_url:
        l_sec = obs_sec.setdefault("loki", {})
        l_sec["enabled"] = True
        l_sec["url"] = loki_url.strip()
        l_sec.setdefault("queries", {})
    if opensearch_url:
        o_sec = obs_sec.setdefault("opensearch", {})
        os_url_clean = opensearch_url.strip()
        o_sec["enabled"] = True
        o_sec["url"] = os_url_clean
        if "mode" not in o_sec or not o_sec.get("mode"):
            low_url = os_url_clean.lower()
            if "kibana" in low_url:
                o_sec["mode"] = "kibana_proxy"
            elif ":5601" in low_url or "dashboards" in low_url or "osd" in low_url:
                o_sec["mode"] = "osd_proxy"
            else:
                o_sec["mode"] = "direct"
        o_sec.setdefault("index", "logs-*")
        o_sec.setdefault("queries", {})
    if sentry_url:
        s_sec = obs_sec.setdefault("sentry", {})
        s_sec["enabled"] = True
        s_sec["url"] = sentry_url.strip()
        s_sec.setdefault("token_env", "SENTRY_AUTH_TOKEN")
    if clickhouse_url:
        c_sec = obs_sec.setdefault("clickhouse", {})
        c_sec["enabled"] = True
        c_sec["url"] = clickhouse_url.strip()
        c_sec.setdefault("queries", {})
    if alertmanager_url:
        a_sec = obs_sec.setdefault("alertmanager", {})
        a_sec["enabled"] = True
        a_sec["url"] = alertmanager_url.strip()
    if datadog_site:
        d_sec = obs_sec.setdefault("datadog", {})
        d_sec["enabled"] = True
        d_sec["site"] = datadog_site.strip()
        d_sec.setdefault("api_key_env", "DD_API_KEY")
        d_sec.setdefault("app_key_env", "DD_APPLICATION_KEY")
    if posthog_url:
        ph_sec = obs_sec.setdefault("posthog", {})
        ph_sec["enabled"] = True
        ph_sec["url"] = posthog_url.strip()
        ph_sec.setdefault("token_env", "POSTHOG_API_KEY")
    if zabbix_url:
        z_sec = obs_sec.setdefault("zabbix", {})
        z_sec["enabled"] = True
        z_sec["url"] = zabbix_url.strip()
        z_sec.setdefault("token_env", "ZABBIX_API_TOKEN")
    if traces_url:
        t_sec = obs_sec.setdefault("traces", {})
        t_sec["enabled"] = True
        t_sec["url"] = traces_url.strip()
        t_sec.setdefault("backend", "tempo")

    any_conn = any((
        prometheus_url, grafana_url, loki_url, opensearch_url, sentry_url,
        clickhouse_url, alertmanager_url, datadog_site, posthog_url, zabbix_url, traces_url,
        skip_observability,
    ))
    if any_conn:
        obs_sec["configured"] = True

    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(dump_project_config_yaml(raw_cfg))

    return {
        "status": "ok",
        "product_context_path": ctx_rel,
        "product_context_created": created_context,
        "signals_dir": sig_rel,
        "observability_configured": bool(obs_sec.get("configured")),
        "enabled_connectors": [
            name for name, (cfg_key, _fn, _desc) in EXTERNAL_CONNECTORS.items()
            if isinstance(obs_sec.get(cfg_key), dict) and obs_sec[cfg_key].get("enabled")
        ],
    }
