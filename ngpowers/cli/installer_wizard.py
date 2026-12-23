"""Interactive setup wizard, TTY trigger predicate, and action-flag conflict resolution."""

from __future__ import annotations

import argparse
import os
from typing import Any, Dict, List, Optional

from ngpowers.cli.installer_links import SUPPORTED_ENVS
from ngpowers.cli.profile_manager import detect_repo_profile
from ngpowers.core.config import inspect_testing_tier_path


def _resolve_action(parser: argparse.ArgumentParser, args: argparse.Namespace) -> str:
    """Resolve installer action and fail closed on conflicting action flags or positional args."""
    flag_actions = [
        name
        for name, enabled in (
            ("init", bool(getattr(args, "init", False))),
            ("reconfigure", bool(getattr(args, "reconfigure", False))),
            ("update", bool(getattr(args, "update", False))),
            ("uninstall", bool(getattr(args, "uninstall", False))),
        )
        if enabled
    ]
    if len(flag_actions) > 1:
        parser.error(f"Conflicting action flags: {', '.join('--' + a for a in flag_actions)}")
    pos_action = getattr(args, "action", None)
    if flag_actions and pos_action and pos_action != flag_actions[0]:
        parser.error(
            f"Conflicting action arguments: positional '{pos_action}' and flag '--{flag_actions[0]}'"
        )
    return flag_actions[0] if flag_actions else (pos_action or "install")


def _should_run_wizard(args: argparse.Namespace, action: str, is_tty: bool) -> bool:
    """Return True when the interactive setup wizard should run instead of non-interactive flags."""
    has_explicit_override = any(
        v is not None
        for v in (
            args.org_mode,
            args.agent_roster,
            args.include_admin_skills,
            args.mcp_mode,
            args.lang,
            args.template_pack,
            args.scope,
            args.env or None,
            args.events,
            True if args.onboard_pslc else None,
            args.board,
            args.board_port,
            args.board_launch,
            args.board_driver,
            args.board_mcp_app,
        )
    )
    return bool(
        is_tty
        and not args.non_interactive
        and (
            args.interactive
            or (
                action in ("init", "reconfigure")
                and not has_explicit_override
                and not args.preset
                and not args.events
                and not args.board
            )
        )
    )


def run_interactive_wizard(target_dir: str) -> Dict[str, Any]:
    """7-step adaptive interactive setup wizard ('what is needed & how strictly')."""
    detected = detect_repo_profile(target_dir)
    print("\n=== NGPowers Adaptive Interactive Installer ===")
    print(f"Detected stacks: {', '.join(detected['detected_stacks']) or 'none'}")
    print(f"Detected IDEs  : {', '.join(detected['detected_ides']) or 'none'}\n")

    def ask(prompt_txt: str, default: str) -> str:
        ans = input(f"{prompt_txt} [{default}]: ").strip()
        return ans or default

    scope_map = {"1": "pdlc", "2": "pslc", "3": "e2e"}
    print("Step 1 - Choose Lifecycle Contour:")
    print("  1) PDLC Only (Product/Feature Delivery)")
    print("  2) AI-PSLC Only (Operations, Runbooks, Incidents)")
    print("  3) E2E (PDLC + PSLC + Seamless Bridge)")
    s1 = ask("Selection (1/2/3)", "1")
    lifecycle = scope_map.get(s1, "pdlc")

    pdlc_subscope = "all"
    pdlc_depth = "standard"
    pslc_autonomy = "R2"

    print("\nStep 2 - Depth & Autonomy:")
    if lifecycle in ("pdlc", "e2e"):
        sub_map = {"1": "all", "2": "discovery", "3": "delivery"}
        pdlc_subscope = sub_map.get(ask("  PDLC Subscope (1=all, 2=discovery, 3=delivery)", "1"), "all")
        dep_map = {"1": "lite", "2": "standard", "3": "strict"}
        pdlc_depth = dep_map.get(ask("  PDLC Strictness (1=lite, 2=standard, 3=strict)", "2"), "standard")
    detected_rt = detected.get("detected_runtime") or {}
    runtime_mode = ""
    runtime_ns = ""
    runtime_stack = ""
    runtime_compose = ""
    if lifecycle in ("pslc", "e2e"):
        auto_map = {"1": "R1", "2": "R2", "3": "R3", "4": "R4"}
        pslc_autonomy = auto_map.get(
            ask("  PSLC Autonomy (1=Advisory R1, 2=Supervised R2, 3=Guided R3, 4=Autonomous R4)", "2"),
            "R2",
        )
        orr_map = {"1": "strict_only", "2": "always", "3": "advisory", "4": "off"}
        orr_enforcement = orr_map.get(
            ask("  ORR Gate Enforcement (1=strict_only, 2=always, 3=advisory, 4=off)", "1"),
            "strict_only",
        )
        det_mode = detected_rt.get("primary_mode", "local_only")
        default_rt = "release_artifact" if det_mode == "local_only" else det_mode
        if det_mode == "local_only":
            print("  [Note] No cluster/server orchestrator detected (local_only). Consider 'release_artifact' or 'local_dev' (or pdlc-only).")
        rt_map = {
            "1": "kubernetes",
            "2": "docker_compose",
            "3": "docker_swarm",
            "4": "systemd",
            "5": "release_artifact",
            "6": "local_dev",
        }
        rt_rev = {v: k for k, v in rt_map.items()}
        rt_choice = ask(
            "  PSLC Runtime (1=kubernetes, 2=docker_compose, 3=docker_swarm, 4=systemd, 5=release_artifact, 6=local_dev)",
            rt_rev.get(default_rt, "5"),
        )
        runtime_mode = rt_map.get(rt_choice, default_rt)
        if runtime_mode == "kubernetes":
            runtime_ns = ask("  Kubernetes Namespace", detected_rt.get("namespace_hint") or "default")
        elif runtime_mode == "docker_compose":
            runtime_compose = ask("  Compose File", detected_rt.get("compose_file") or "docker-compose.yml")
        elif runtime_mode == "docker_swarm":
            runtime_stack = ask("  Docker Swarm Stack Name", "app")
    else:
        orr_enforcement = "strict_only"

    print("\nStep 3 - Install Scope, Language & Team Size:")
    inst_scope = {"1": "project", "2": "global"}.get(ask("  Install scope (1=project, 2=global)", "1"), "project")
    raw_lang = ask("  Artifact & template language (en / ru / custom)", "en").strip().lower() or "en"
    lang_code = "en" if raw_lang.startswith("en") else ("ru" if raw_lang.startswith("ru") else raw_lang.split("-", 1)[0])
    default_pack = "ru" if lang_code == "ru" else "en"
    template_pack = default_pack
    try:
        from ngpowers.core.template_packs import discover_template_packs
        avail_packs = discover_template_packs(project_root=target_dir)
        custom_packs = [n for n, m in sorted(avail_packs.items()) if m.get("scope") != "builtin"]
        if custom_packs:
            print(f"    Available custom template packs: {', '.join(custom_packs)}")
        chosen_pack = ask(
            f"  Template pack ({', '.join(sorted(avail_packs.keys()))})",
            default_pack if default_pack in avail_packs else "en",
        ).strip()
        if chosen_pack in avail_packs:
            template_pack = chosen_pack
    except Exception:
        template_pack = default_pack
    org_mode = {"1": "solo", "2": "small_team", "3": "platform_enabling"}.get(
        ask("  Org profile (1=solo, 2=small_team, 3=platform_enabling)", "2"), "small_team"
    )

    print("\nStep 4 - Stacks, Addons & Specs Topology:")
    default_stacks = ",".join(detected["detected_stacks"])
    raw_stacks = ask("  Stacks (comma-separated)", default_stacks)
    stacks = [s.strip() for s in raw_stacks.split(",") if s.strip()]
    raw_addons = ask("  Optional addons (comma-separated, e.g. events,board)", "")
    addons = [a.strip().lower() for a in raw_addons.split(",") if a.strip()]

    board_setup: Optional[Dict[str, Any]] = None
    if "board" in addons:
        print("  [Board Addon] Local Kanban cockpit configuration:")
        raw_port = ask("    Board port (1024-65535)", "27420")
        try:
            b_port = int(raw_port)
            if not (1024 <= b_port <= 65535):
                b_port = 27420
        except ValueError:
            b_port = 27420
        b_launch = {"1": "on_demand", "2": "auto_on_ide"}.get(
            ask("    Launch mode (1=on_demand, 2=auto_on_ide)", "1"),
            "on_demand",
        )
        b_driver = ask(
            "    Execution driver (auto / antigravity / cli_runner / builtin_llm / ide_pickup)",
            "auto",
        ).strip().lower() or "auto"
        board_setup = {
            "port": b_port,
            "launch_mode": b_launch,
            "execution_driver": b_driver,
            "mcp_app": False,
        }

    print("\nStep 5 - Target IDEs & Base Branch:")
    default_ides = ",".join(detected["detected_ides"] or ["antigravity"])
    raw_ides = ask(f"  IDEs ({', '.join(SUPPORTED_ENVS)})", default_ides)
    ides = [i.strip() for i in raw_ides.split(",") if i.strip() in SUPPORTED_ENVS] or ["antigravity"]
    if board_setup is not None and "antigravity" in ides:
        ans_mcp_app = ask("  Enable native Antigravity MCP App board panel (aux_pane/global)? [y/N]", "n")
        board_setup["mcp_app"] = ans_mcp_app.strip().lower() in ("y", "yes", "true", "1")
    target_branch = ask("  Target Git Branch (main / master / develop)", detected.get("default_branch") or "main")

    detected_testing = detected.get("detected_testing") or {}
    detected_testing_paths = detected.get("detected_testing_paths") or {}
    detected_candidates = detected.get("detected_testing_candidates") or {}

    def _format_candidate(cand: Dict[str, Any]) -> str:
        fws = ", ".join(cand.get("frameworks") or []) or "heuristic"
        emb = " [embedded in frontend]" if cand.get("embedded_in_frontend") else ""
        return f"{cand.get('path')} ({fws}){emb}"

    def _prompt_tier_path(tier_key: str, label: str, default_path: str) -> str:
        cands = list(detected_candidates.get(tier_key) or [])
        if cands:
            print(f"    Detected {label} candidate(s):")
            for idx, cand in enumerate(cands, 1):
                print(f"      {idx}. {_format_candidate(cand)}")
        best_default = (cands[0].get("path") if cands else "") or default_path
        chosen = ask(
            f"    {label} directory/repo path (relative like ../qa or absolute)",
            best_default,
        )
        while chosen:
            abs_chosen = os.path.abspath(chosen if os.path.isabs(chosen) else os.path.join(target_dir, chosen))
            if os.path.isdir(abs_chosen):
                fw_info = inspect_testing_tier_path(abs_chosen, tier_key)
                if fw_info.get("framework_status") == "mismatch":
                    print(f"    [WARN] {fw_info.get('warning')}")
                    keep = ask("    Keep this path anyway? (y/n)", "n").lower().startswith("y")
                    if keep:
                        break
                    chosen = ask(
                        f"    Enter corrected {label} path (or leave empty to skip)",
                        best_default if best_default != chosen else "",
                    )
                    continue
            break
        return chosen

    print("\nStep 6 - Testing Contours (auto-detected; confirm or adjust, do NOT invent missing contours):")
    has_api_e2e = ask(
        "  Enable API E2E testing gate? (y/n)",
        "y" if detected_testing.get("api_e2e") else "n",
    ).lower().startswith("y")
    api_e2e_path = ""
    api_e2e_cmd = ""
    if has_api_e2e:
        api_e2e_path = _prompt_tier_path("api_e2e", "API E2E", detected_testing_paths.get("api_e2e", ""))
        api_e2e_cmd = ask("    API E2E command (optional, Enter for default)", "")

    has_ui_e2e = ask(
        "  Enable UI/Playwright E2E testing gate? (y/n)",
        "y" if detected_testing.get("ui_e2e") else "n",
    ).lower().startswith("y")
    ui_e2e_path = ""
    ui_e2e_cmd = ""
    if has_ui_e2e:
        ui_e2e_path = _prompt_tier_path("ui_e2e", "UI/Playwright E2E", detected_testing_paths.get("ui_e2e", ""))
        ui_e2e_cmd = ask("    UI E2E command (optional, Enter for Playwright default)", "")

    obs_setup: Optional[Dict[str, Any]] = None
    init_product_ctx = False
    if lifecycle in ("pdlc", "e2e") and pdlc_subscope in ("all", "discovery"):
        obs_hints: Dict[str, Any] = {}
        try:
            from ngpowers.ops.observability_connectors import detect_observability_hints
            obs_hints = detect_observability_hints(target_dir)
        except Exception:
            obs_hints = {}
        _obs_hint_keys = (
            "prometheus", "grafana", "loki", "opensearch", "kibana",
            "sentry", "clickhouse", "alertmanager", "datadog", "posthog", "zabbix", "traces",
        )
        detected_obs_names = [k for k in _obs_hint_keys if (obs_hints.get(k) or {}).get("detected")]
        print("\nStep 7 - Product Owner Context & Observability (Optional, auto-detected):")
        if detected_obs_names:
            print(f"  [Auto-detected observability hints]: {', '.join(detected_obs_names)}")
        init_product_ctx = ask("  Create docs/product/product_context.md if missing? (y/n)", "y").lower().startswith("y")
        want_obs = ask(
            "  Connect read-only Observability (Prometheus / Grafana / Loki / OpenSearch / Sentry / ClickHouse / ...) for PO & SRE? (y/n)",
            "y" if detected_obs_names else "n",
        ).lower().startswith("y")
        if want_obs:
            available_obs = (
                "prometheus", "grafana", "loki", "opensearch", "sentry",
                "clickhouse", "alertmanager", "datadog", "posthog", "zabbix", "traces",
            )
            default_list: List[str] = []
            for k in detected_obs_names:
                mapped = "opensearch" if k == "kibana" else k
                if mapped in available_obs and mapped not in default_list:
                    default_list.append(mapped)
            default_sel = ",".join(default_list) if default_list else "prometheus,grafana"
            print(f"    Available: {', '.join(available_obs)} (or 'all')")
            sel_raw = ask("    Select connectors (comma-separated)", default_sel)
            sel_tokens = [s.strip().lower() for s in sel_raw.split(",") if s.strip()]
            selected_obs = set(available_obs) if "all" in sel_tokens else set(sel_tokens)

            p_url = ask("    Prometheus / VictoriaMetrics URL", (obs_hints.get("prometheus") or {}).get("url_hint", "")) if "prometheus" in selected_obs else ""
            g_url = ask("    Grafana URL", (obs_hints.get("grafana") or {}).get("url_hint", "")) if "grafana" in selected_obs else ""
            g_tok = ask("    Grafana token ENV var name", "GRAFANA_API_TOKEN") if g_url else "GRAFANA_API_TOKEN"
            l_url = ask("    Loki URL", (obs_hints.get("loki") or {}).get("url_hint", "")) if "loki" in selected_obs else ""
            os_hint = (obs_hints.get("opensearch") or {}).get("url_hint", "") or (obs_hints.get("kibana") or {}).get("url_hint", "")
            os_url = ask("    OpenSearch / Elasticsearch / Kibana (PVS) URL", os_hint) if "opensearch" in selected_obs else ""
            s_url = ask("    Sentry / GlitchTip URL", (obs_hints.get("sentry") or {}).get("url_hint", "")) if "sentry" in selected_obs else ""
            ch_url = ask("    ClickHouse HTTP URL", (obs_hints.get("clickhouse") or {}).get("url_hint", "")) if "clickhouse" in selected_obs else ""
            am_url = ask("    Alertmanager URL", (obs_hints.get("alertmanager") or {}).get("url_hint", "")) if "alertmanager" in selected_obs else ""
            dd_site = ask("    Datadog site (e.g. datadoghq.com)", "datadoghq.com") if "datadog" in selected_obs else ""
            ph_url = ask("    PostHog URL", (obs_hints.get("posthog") or {}).get("url_hint", "")) if "posthog" in selected_obs else ""
            zb_url = ask("    Zabbix URL", (obs_hints.get("zabbix") or {}).get("url_hint", "")) if "zabbix" in selected_obs else ""
            tr_url = ask("    Traces URL — Tempo / Jaeger", (obs_hints.get("traces") or {}).get("url_hint", "")) if "traces" in selected_obs else ""
            any_obs_url = any((p_url, g_url, l_url, os_url, s_url, ch_url, am_url, dd_site, ph_url, zb_url, tr_url))
            obs_setup = {
                "prometheus_url": p_url,
                "grafana_url": g_url,
                "grafana_token_env": g_tok,
                "loki_url": l_url,
                "opensearch_url": os_url,
                "sentry_url": s_url,
                "clickhouse_url": ch_url,
                "alertmanager_url": am_url,
                "datadog_site": dd_site,
                "posthog_url": ph_url,
                "zabbix_url": zb_url,
                "traces_url": tr_url,
                "skip_observability": not any_obs_url,
            }
        else:
            obs_setup = {"skip_observability": True}

    return {
        "install_scope": inst_scope,
        "language": lang_code,
        "template_pack": template_pack,
        "org_mode": org_mode,
        "lifecycle_scope": lifecycle,
        "pdlc_subscope": pdlc_subscope,
        "pdlc_depth": pdlc_depth,
        "pslc_autonomy": pslc_autonomy,
        "orr_enforcement": orr_enforcement,
        "pslc_runtime": {
            "mode": runtime_mode,
            "namespace": runtime_ns,
            "stack": runtime_stack,
            "compose_file": runtime_compose,
            "deploy_target": "local",
        } if runtime_mode else None,
        "observability_setup": obs_setup,
        "board_setup": board_setup,
        "init_product_context": init_product_ctx,
        "bridge_transport": "local_db",
        "stacks": stacks,
        "addons": addons,
        "ides": ides,
        "target_branch": target_branch,
        "testing_tiers": {
            "unit": {"enabled": True, "min_coverage": 80.0},
            "api_e2e": {
                "enabled": has_api_e2e,
                "path": api_e2e_path,
                "repo_mode": "auto",
                "command": api_e2e_cmd,
                "pr_command": "",
                "release_command": "",
            },
            "ui_e2e": {
                "enabled": has_ui_e2e,
                "path": ui_e2e_path,
                "repo_mode": "auto",
                "command": ui_e2e_cmd,
                "pr_command": "",
                "release_command": "",
            },
        },
    }
