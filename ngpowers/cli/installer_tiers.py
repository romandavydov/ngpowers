"""Testing tier verification and interactive confirmation helpers for the installer."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional
import yaml

from ngpowers.core.config import resolve_config_path, resolve_testing_tiers


def _collect_testing_tiers_verification(
    target_dir: str,
    detected: Dict[str, Any],
    existing_raw_tiers: Optional[Dict[str, Any]] = None,
    user_confirmed: bool = False,
) -> List[Dict[str, Any]]:
    """Identify E2E testing tiers needing user confirmation (mismatch, unset with candidates, or auto-filled)."""
    tiers_info = resolve_testing_tiers(target_dir)
    candidates_map = detected.get("detected_testing_candidates") or {}
    det_paths = detected.get("detected_testing_paths") or {}
    raw_tiers = existing_raw_tiers or {}
    items: List[Dict[str, Any]] = []

    for tier_key in ("api_e2e", "ui_e2e"):
        t_info = tiers_info.get(tier_key) or {}
        suggested = [dict(c) for c in (candidates_map.get(tier_key) or [])]
        det_fallback = str(det_paths.get(tier_key) or "").strip()
        if det_fallback and not any(c.get("path") == det_fallback for c in suggested):
            suggested.append({
                "path": det_fallback,
                "frameworks": [],
                "embedded_in_frontend": False,
                "component": None,
            })

        raw_entry = raw_tiers.get(tier_key) if isinstance(raw_tiers.get(tier_key), dict) else {}
        had_explicit_path = bool(str(raw_entry.get("path") or "").strip()) if raw_entry else False
        raw_path = str(t_info.get("raw_path") or "").strip()

        if t_info.get("enabled") and t_info.get("framework_status") == "mismatch":
            items.append({
                "tier": tier_key,
                "reason": "framework_mismatch",
                "configured_path": raw_path,
                "warning": t_info.get("framework_warning") or "",
                "unit_frameworks": list(t_info.get("unit_frameworks") or []),
                "suggested_candidates": suggested,
            })
        elif not raw_path and suggested:
            items.append({
                "tier": tier_key,
                "reason": "unconfirmed_candidate",
                "configured_path": "",
                "enabled": bool(t_info.get("enabled")),
                "suggested_candidates": suggested,
            })
        elif not user_confirmed and not had_explicit_path and raw_path and t_info.get("enabled"):
            items.append({
                "tier": tier_key,
                "reason": "auto_detected_unconfirmed",
                "configured_path": raw_path,
                "enabled": True,
                "suggested_candidates": suggested,
            })

    return items


def _prompt_verify_testing_tiers_on_update(target_dir: str, verification_items: List[Dict[str, Any]]) -> bool:
    """Interactively confirm or update unverified/mismatched testing_tiers entries during `ngpowers update`."""
    if not verification_items:
        return False
    cfg_path = resolve_config_path(target_dir)
    if not os.path.isfile(cfg_path):
        return False
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg_data = yaml.safe_load(f) or {}
    except Exception:
        return False
    if not isinstance(cfg_data, dict):
        return False

    verify_cfg = cfg_data.setdefault("verify", {})
    tiers_cfg = verify_cfg.setdefault("testing_tiers", {})
    changed = False

    print("\n[Testing Tiers Verification] Detected E2E contour settings requiring confirmation:")
    for item in verification_items:
        tier_key = item["tier"]
        reason = item["reason"]
        cands = item.get("suggested_candidates") or []
        best_cand = cands[0].get("path") if cands else ""
        if reason == "framework_mismatch":
            print(f"  - {tier_key}: {item.get('warning')}")
        elif reason == "unconfirmed_candidate":
            print(f"  - {tier_key}: path is empty, auto-detected candidate(s):")
        else:
            print(f"  - {tier_key}: auto-detected path '{item.get('configured_path')}':")
        for idx, cand in enumerate(cands, 1):
            emb = " [embedded in frontend]" if cand.get("embedded_in_frontend") else ""
            fws = ", ".join(cand.get("frameworks") or []) or "heuristic"
            print(f"      {idx}. {cand.get('path')} ({fws}){emb}")

        curr_entry = tiers_cfg.get(tier_key) if isinstance(tiers_cfg.get(tier_key), dict) else {}
        default_ans = "y" if best_cand else "n"
        try:
            ans = input(f"  Configure/confirm '{tier_key}' now? (y/n) [{default_ans}]: ").strip().lower() or default_ans
        except EOFError:
            break
        if ans.startswith("y"):
            default_p = best_cand or str(curr_entry.get("path") or "")
            try:
                new_path = input(f"    Path for {tier_key} [{default_p}]: ").strip() or default_p
            except EOFError:
                break
            curr_entry["enabled"] = True
            curr_entry["path"] = new_path
            curr_entry.setdefault("repo_mode", "auto")
            curr_entry.setdefault("command", "")
            curr_entry.setdefault("pr_command", "")
            curr_entry.setdefault("release_command", "")
            tiers_cfg[tier_key] = curr_entry
            changed = True

    if changed:
        from ngpowers.core.config import dump_project_config_yaml
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(dump_project_config_yaml(cfg_data))
        print("[OK] Updated verify.testing_tiers in .ngpowers/config.yml")
    return changed
