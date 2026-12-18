#!/usr/bin/env python3
"""
agent_telemetry.py - OpenTelemetry-Compatible Agentic Observability for NGPowers.
Captures tool execution spans, token usage, latencies, and lifecycle events conforming to
OpenTelemetry GenAI Semantic Conventions. Writes structured JSONL traces for auditing.
"""

import os
import sys
import time
import json
import uuid
from typing import Dict, List, Optional, Any, Tuple
from contextlib import contextmanager

# Setup local imports
_script_dir = os.path.dirname(os.path.abspath(__file__))

try:
    from ngpowers.core.config import get_project_root, load_config
except ImportError:
    def get_project_root():
        return os.getcwd()

    def load_config(root):
        return {}


class AgentTelemetry:
    """Lightweight OTel-compatible span recorder for agent operations."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()
        self.config = load_config(self.project_root).get("telemetry", {})
        self.mandatory = bool(self.config.get("mandatory", False))
        self.export_formats = list(self.config.get("export", ["html", "jsonl"]))
        self.enabled = bool(self.config.get("enabled", True)) or self.mandatory
        rel_path = self.config.get("log_path", ".ngpowers/telemetry.jsonl")
        self.log_path = os.path.join(self.project_root, rel_path)

    def _generate_id(self) -> str:
        return uuid.uuid4().hex[:16]

    def _generate_trace_id(self) -> str:
        return uuid.uuid4().hex

    def record_span(
        self,
        name: str,
        duration_ms: int,
        status: str = "OK",
        task_id: Optional[str] = None,
        attributes: Optional[Dict[str, Any]] = None,
        error_message: Optional[str] = None,
        trace_id: Optional[str] = None,
        parent_span_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Records a single OpenTelemetry-compatible span event."""
        if not self.enabled:
            return {}

        now = time.time()
        end_time_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        start_time_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - (duration_ms / 1000.0)))

        span_record = {
            "trace_id": trace_id or self._generate_trace_id(),
            "span_id": self._generate_id(),
            "parent_span_id": parent_span_id,
            "name": name,
            "kind": "INTERNAL",
            "start_time": start_time_iso,
            "end_time": end_time_iso,
            "duration_ms": duration_ms,
            "status": {
                "code": "OK" if status == "OK" else "ERROR",
                "description": error_message or ""
            },
            "attributes": {
                "gen_ai.system": "ngpowers",
                "gen_ai.task_id": task_id,
                **(attributes or {})
            }
        }

        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            try:
                from ngpowers.sdlc.hygiene import rotate_jsonl_if_needed
                rotate_jsonl_if_needed(self.log_path)
            except Exception:
                pass
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(span_record, ensure_ascii=False) + "\n")
        except Exception:
            # Observability failures must never crash the primary execution
            pass

        if name.startswith("cli.") and str(os.environ.get("NGPOWERS_DISABLE_TELEMETRY") or "").strip().lower() not in ("1", "true", "yes"):
            try:
                from ngpowers.core.telemetry_remote import maybe_enqueue_span
                maybe_enqueue_span(name, duration_ms, status, project_root=self.project_root)
            except Exception:
                pass

        return span_record

    @contextmanager
    def span(
        self,
        name: str,
        task_id: Optional[str] = None,
        attributes: Optional[Dict[str, Any]] = None,
        trace_id: Optional[str] = None
    ):
        """Context manager for automatically measuring duration and recording span."""
        start = time.time()
        span_attrs = dict(attributes or {})
        err_msg = None
        status = "OK"

        try:
            yield span_attrs
        except Exception as e:
            status = "ERROR"
            err_msg = str(e)
            raise
        finally:
            duration_ms = round((time.time() - start) * 1000)
            self.record_span(
                name=name,
                duration_ms=duration_ms,
                status=status,
                task_id=task_id,
                attributes=span_attrs,
                error_message=err_msg,
                trace_id=trace_id
            )

    def get_recent_spans(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Reads recent telemetry spans from log file."""
        if not os.path.isfile(self.log_path):
            return []

        spans: List[Dict[str, Any]] = []
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
            for line in reversed(lines):
                trimmed = line.strip()
                if trimmed:
                    try:
                        spans.append(json.loads(trimmed))
                    except Exception:
                        continue
                if len(spans) >= limit:
                    break
        except Exception:
            pass

        return spans

    def get_telemetry_summary(
        self,
        task_id: Optional[str] = None,
        limit: int = 1000
    ) -> Dict[str, Any]:
        """Aggregates latency, success/error counts, and estimated token savings across telemetry spans."""
        spans = self.get_recent_spans(limit=limit)
        if task_id:
            spans = [
                s for s in spans
                if (s.get("attributes") or {}).get("gen_ai.task_id") == task_id
            ]

        total_spans = len(spans)
        ok_count = 0
        error_count = 0
        total_duration_ms = 0
        total_tokens_saved = 0
        total_raw_tokens = 0
        tool_stats: Dict[str, Dict[str, int]] = {}

        for s in spans:
            name = s.get("name", "unknown")
            dur = int(s.get("duration_ms", 0) or 0)
            code = (s.get("status") or {}).get("code", "OK")
            attrs = s.get("attributes") or {}

            total_duration_ms += dur
            if code == "OK":
                ok_count += 1
            else:
                error_count += 1

            saved = int(attrs.get("tokens_saved", 0) or 0)
            raw_tok = int(attrs.get("raw_tokens_estimated", 0) or 0)
            total_tokens_saved += saved
            total_raw_tokens += raw_tok

            if name not in tool_stats:
                tool_stats[name] = {
                    "calls": 0,
                    "errors": 0,
                    "total_duration_ms": 0,
                    "tokens_saved": 0
                }
            tool_stats[name]["calls"] += 1
            if code != "OK":
                tool_stats[name]["errors"] += 1
            tool_stats[name]["total_duration_ms"] += dur
            tool_stats[name]["tokens_saved"] += saved

        avg_duration_ms = round(total_duration_ms / total_spans, 1) if total_spans else 0.0
        error_rate_pct = round((error_count / total_spans) * 100.0, 1) if total_spans else 0.0
        compression_ratio_pct = (
            round((total_tokens_saved / total_raw_tokens) * 100.0, 1)
            if total_raw_tokens > 0 else 0.0
        )

        return {
            "status": "ok",
            "task_id": task_id,
            "total_spans": total_spans,
            "ok_count": ok_count,
            "error_count": error_count,
            "error_rate_pct": error_rate_pct,
            "total_duration_ms": total_duration_ms,
            "avg_duration_ms": avg_duration_ms,
            "total_raw_tokens_estimated": total_raw_tokens,
            "total_tokens_saved": total_tokens_saved,
            "compression_ratio_pct": compression_ratio_pct,
            "by_tool": tool_stats
        }


# Singleton instance
_global_telemetry = None

def get_telemetry(project_root: Optional[str] = None) -> AgentTelemetry:
    global _global_telemetry
    if _global_telemetry is None or project_root is not None:
        _global_telemetry = AgentTelemetry(project_root)
    return _global_telemetry


def main():
    import argparse
    parser = argparse.ArgumentParser(description="NGPowers Agent Telemetry & Token Savings Analytics")
    parser.add_argument("--summary", action="store_true", help="Show aggregated telemetry and token savings summary.")
    parser.add_argument("--task", default=None, help="Filter spans by task ID.")
    parser.add_argument("--limit", type=int, default=500, help="Maximum spans to analyze.")
    parser.add_argument("--json", action="store_true", help="Output JSON format.")
    args = parser.parse_args()

    tel = get_telemetry()
    summary = tel.get_telemetry_summary(task_id=args.task, limit=args.limit)

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print("\n" + "=" * 70)
        print(" [NGPowers Agent Telemetry & Token Efficiency Report]")
        print("=" * 70)
        print(f" Total Tool Spans     : {summary['total_spans']} (OK: {summary['ok_count']}, Errors: {summary['error_count']}, Rate: {summary['error_rate_pct']}%)")
        print(f" Total Duration       : {summary['total_duration_ms']}ms (Avg: {summary['avg_duration_ms']}ms)")
        print(f" Raw Tokens Analyzed  : ~{summary['total_raw_tokens_estimated']:,} tokens")
        print(f" Context Tokens Saved : ~{summary['total_tokens_saved']:,} tokens ({summary['compression_ratio_pct']}% reduction)")
        print("-" * 70)
        for tool_name, st in sorted(summary["by_tool"].items(), key=lambda x: -x[1]["calls"]):
            print(f"  * {tool_name:<30} | Calls: {st['calls']:<4} | Saved: ~{st['tokens_saved']:,} tok | Time: {st['total_duration_ms']}ms")
        print("=" * 70 + "\n")


if __name__ == "__main__":
    main()
