#!/usr/bin/env python3
"""
network_cli.py - Diagnostics and mirror management CLI (`ngpowers network`).
Supports offline inspection (`status`, `resolve`), active probing (`probe`),
sticky cache reset (`reset`), and manual telemetry spool flushing (`flush`).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence

from ngpowers.core.config import bootstrap_framework_paths, get_project_root
from ngpowers.core.mirror_state import MirrorStateStore
from ngpowers.core.network import (
    MIRROR_DOMAINS,
    SERVICE_SPECS,
    DeadlineHttpTransport,
    EndpointResolver,
    _build_service_url,
)

bootstrap_framework_paths()


def get_network_status(
    *,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    mirror_bases: Optional[Mapping[str, Mapping[str, str]]] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Return offline mirror configuration, sticky-cache state, and resolved endpoints (<5ms)."""
    cur = time.time() if now is None else float(now)
    resolver = EndpointResolver(
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        mirror_bases=mirror_bases,
    )
    store = resolver.state_store
    state = store.load()
    eff_mirror, cache_src = store.get_effective_mirror(now=cur)
    sticky_active = state.get("active_mirror") == "ru" and cur < float(state.get("expires_at") or 0.0)
    offline_active = cur < float(state.get("offline_until") or 0.0)

    resolved: Dict[str, Dict[str, Any]] = {}
    overall_mode = "auto"
    overall_source = "default"
    for svc in SERVICE_SPECS:
        t = resolver.resolve(svc, now=cur)
        overall_mode = t.mode if not t.is_explicit else overall_mode
        overall_source = t.source if not t.is_explicit else overall_source
        resolved[svc] = {
            "primary_url": t.primary_url,
            "fallback_url": t.fallback_url,
            "primary_mirror": t.primary_mirror,
            "fallback_mirror": t.fallback_mirror,
            "mode": t.mode,
            "source": t.source,
            "is_explicit": t.is_explicit,
        }

    net_cfg = resolver.network_config
    return {
        "status": "ok",
        "mirror_mode": overall_mode,
        "effective_mirror": eff_mirror,
        "cache_reason": cache_src,
        "source": overall_source,
        "cache_dir": resolver.cache_dir,
        "state_file": store.state_path,
        "sticky_active": sticky_active,
        "offline_cooldown_active": offline_active,
        "expires_at": float(state.get("expires_at") or 0.0),
        "next_probe_after": float(state.get("next_probe_after") or 0.0),
        "offline_until": float(state.get("offline_until") or 0.0),
        "consecutive_dev_failures": int(state.get("consecutive_dev_failures") or 0),
        "last_failure": state.get("last_failure"),
        "timeouts_ms": {
            "connect": int(net_cfg.get("connect_timeout_ms") or 800),
            "read": int(net_cfg.get("read_timeout_ms") or 1200),
            "attempt_deadline": int(net_cfg.get("attempt_deadline_ms") or 1500),
        },
        "resolved_endpoints": resolved,
    }


def resolve_service_endpoint(
    service: str,
    *,
    path: str = "",
    mirror_override: Optional[str] = None,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    mirror_bases: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> Dict[str, Any]:
    """Resolve primary/fallback URLs for one service without performing network I/O."""
    resolver = EndpointResolver(
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        mirror_bases=mirror_bases,
    )
    t = resolver.resolve(service, path=path, mirror_override=mirror_override)
    return {
        "status": "ok",
        "service": t.service,
        "mode": t.mode,
        "primary_url": t.primary_url,
        "fallback_url": t.fallback_url,
        "primary_mirror": t.primary_mirror,
        "fallback_mirror": t.fallback_mirror,
        "source": t.source,
        "is_explicit": t.is_explicit,
        "disabled_reason": t.disabled_reason,
    }


def probe_endpoints(
    *,
    service: str = "updates",
    mirror_override: Optional[str] = None,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    mirror_bases: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> Dict[str, Any]:
    """Actively probe `.dev` and `.ru` (or explicit override) with bounded transport."""
    resolver = EndpointResolver(
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        mirror_bases=mirror_bases,
    )
    net_cfg = resolver.network_config
    transport = DeadlineHttpTransport(
        connect_timeout_ms=int(net_cfg.get("connect_timeout_ms") or 800),
        read_timeout_ms=int(net_cfg.get("read_timeout_ms") or 1200),
        attempt_deadline_ms=int(net_cfg.get("attempt_deadline_ms") or 1500),
        ca_bundle=str(net_cfg.get("ca_bundle") or ""),
        proxy_url=str(net_cfg.get("proxy_url") or ""),
        env=env,
    )

    services = list(SERVICE_SPECS.keys()) if service == "all" else [service]
    results: List[Dict[str, Any]] = []
    any_ok = False

    for svc in services:
        t = resolver.resolve(svc, mirror_override=mirror_override)
        if t.mode == "off" or not t.primary_url:
            results.append({
                "service": svc,
                "mirror": "off",
                "url": "",
                "ok": False,
                "status_code": 0,
                "rtt_ms": 0,
                "failure_kind": "disabled",
                "detail": t.disabled_reason or "disabled",
            })
            continue

        if t.is_explicit:
            targets = [("explicit", t.primary_url)]
        elif mirror_override in MIRROR_DOMAINS:
            targets = [(mirror_override, _build_service_url(svc, mirror_override, mirror_bases=mirror_bases))]
        else:
            targets = [
                ("dev", _build_service_url(svc, "dev", mirror_bases=mirror_bases)),
                ("ru", _build_service_url(svc, "ru", mirror_bases=mirror_bases)),
            ]

        for m_tag, url in targets:
            expect_json = svc in ("updates",)
            resp = transport.execute(
                url,
                method="GET",
                expect_json=expect_json,
                mirror_tag=m_tag,
                check_dns_sinkhole=(not t.is_explicit and m_tag in MIRROR_DOMAINS and mirror_bases is None),
            )
            ok = resp.ok or (svc in ("telemetry", "docs", "web") and 200 <= resp.status_code < 400)
            if ok:
                any_ok = True
            results.append({
                "service": svc,
                "mirror": m_tag,
                "url": url,
                "ok": ok,
                "status_code": resp.status_code,
                "rtt_ms": resp.rtt_ms,
                "failure_kind": resp.failure_kind.value,
                "detail": resp.error,
            })

    return {
        "status": "ok" if any_ok else "unreachable",
        "any_ok": any_ok,
        "probes": results,
    }


def reset_mirror_state(cache_dir: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Reset sticky negative-cache state back to primary `.dev`."""
    cdir = cache_dir
    if cdir is None and env and env.get("NGPOWERS_CACHE_DIR"):
        cdir = str(env["NGPOWERS_CACHE_DIR"])
    store = MirrorStateStore(cdir)
    ok = store.reset()
    return {
        "status": "ok" if ok else "error",
        "state_file": store.state_path,
        "effective_mirror": "dev",
    }


def _print_human_status(data: Dict[str, Any]) -> None:
    print("NGPowers Network & Mirror Status")
    print(f"  Mirror Mode      : {data['mirror_mode']} (source: {data['source']})")
    print(f"  Effective Mirror : {data['effective_mirror']} ({data['cache_reason']})")
    print(f"  Sticky Active    : {data['sticky_active']} | Offline Cooldown: {data['offline_cooldown_active']}")
    print(f"  Cache State File : {data['state_file']}")
    if data.get("last_failure"):
        lf = data["last_failure"]
        print(f"  Last Failure     : {lf.get('mirror')} / {lf.get('service')} -> {lf.get('reason')} ({lf.get('at')})")
    print("  Resolved Endpoints:")
    for svc, info in (data.get("resolved_endpoints") or {}).items():
        print(f"    - {svc:10s}: {info.get('primary_url') or 'disabled'} (fallback={info.get('fallback_url') or '-'})")


def main(argv: Optional[Sequence[str]] = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dir", "--project-root", dest="project_root", default=None, help="Project root directory")
    common.add_argument("--json", action="store_true", help="Output JSON")

    parser = argparse.ArgumentParser(
        prog="ngpowers network",
        description="Inspect mirror failover state, resolve endpoints, and probe .dev/.ru health",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="subcommand")

    sub.add_parser("status", parents=[common], help="Show local mirror cache and resolved endpoints (offline)")

    p_res = sub.add_parser("resolve", parents=[common], help="Resolve target endpoint for a service")
    p_res.add_argument("--service", choices=sorted(SERVICE_SPECS.keys()), default="telemetry")
    p_res.add_argument("--path", default="", help="Optional URL path override")
    p_res.add_argument("--mirror", choices=["auto", "dev", "ru", "off"], default=None)

    p_probe = sub.add_parser("probe", parents=[common], help="Actively probe .dev and .ru endpoints")
    p_probe.add_argument("--service", choices=sorted(list(SERVICE_SPECS.keys()) + ["all"]), default="updates")
    p_probe.add_argument("--mirror", choices=["auto", "dev", "ru"], default=None)
    p_probe.add_argument("--strict", action="store_true", help="Return exit code 1 when all probed endpoints fail")

    sub.add_parser("reset", parents=[common], help="Clear sticky mirror cache and restore .dev primary")
    sub.add_parser("flush", parents=[common], help="Flush queued remote telemetry events synchronously")

    args = parser.parse_args(list(argv) if argv is not None else None)
    subcmd = args.subcommand or "status"
    root = os.path.abspath(args.project_root) if args.project_root else get_project_root()

    if subcmd == "status":
        res = get_network_status(project_root=root)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            _print_human_status(res)
        return 0

    if subcmd == "resolve":
        res = resolve_service_endpoint(
            args.service,
            path=args.path,
            mirror_override=args.mirror,
            project_root=root,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"{res['service']}: primary={res['primary_url'] or 'disabled'} fallback={res['fallback_url'] or '-'} ({res['source']})")
        return 0

    if subcmd == "probe":
        res = probe_endpoints(service=args.service, mirror_override=args.mirror, project_root=root)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            for p in res["probes"]:
                st_label = f"OK {p['status_code']} ({p['rtt_ms']}ms)" if p["ok"] else f"FAIL ({p['failure_kind']}: {p['detail']})"
                print(f"  [{p['service']}:{p['mirror']}] {p['url']} -> {st_label}")
        if args.strict and not res["any_ok"]:
            return 1
        return 0

    if subcmd == "reset":
        res = reset_mirror_state()
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Reset mirror state ({res['state_file']}) -> effective_mirror=dev")
        return 0

    if subcmd == "flush":
        try:
            from ngpowers.core.telemetry_remote import flush_telemetry_queue
            res = flush_telemetry_queue(project_root=root)
        except Exception as exc:
            res = {"status": "unavailable", "sent": 0, "remaining": 0, "mirror_used": "", "error": str(exc)}
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Telemetry flush: status={res['status']} sent={res['sent']} remaining={res['remaining']} mirror={res['mirror_used'] or '-'}")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
