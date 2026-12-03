#!/usr/bin/env bash
# Opt-in NGPowers Day 1 PSLC Gate helpers for Bash deploy scripts (deploy.sh)
# Usage:
#   PSLC_GATE=1 PSLC_ALLOW_HIGH_RISK=0 PSLC_TASK_ID=TASK-100 source deploy-pslc-gate.sh
#   ngpowers_pre_deploy_gate "prod" "main" "core-engine" "api-gateway"
#   # ... perform deployment ...
#   ngpowers_post_deploy_gate "core-engine" "prod" "curl -sf http://localhost:8080/healthz" "k8s_logs"

ngpowers_pre_deploy_gate() {
  local env="${1:-prod}"
  local base_ref="${2:-main}"
  shift 2 || true
  local services=("$@")

  if [[ "${PSLC_GATE:-0}" != "1" && "${PSLC_GATE:-false}" != "true" ]]; then
    return 0
  fi

  local cmd=(ngpowers change pre-deploy --env "$env" --base "$base_ref" --json --services "${services[@]}")
  [[ -n "${PSLC_TASK_ID:-}" ]] && cmd+=(--task "$PSLC_TASK_ID")
  [[ "${PSLC_ALLOW_HIGH_RISK:-0}" == "1" || "${PSLC_ALLOW_HIGH_RISK:-false}" == "true" ]] && cmd+=(--allow-high-risk)
  [[ "${DRY_RUN:-0}" == "1" || "${DRY_RUN:-false}" == "true" ]] && cmd+=(--dry-run)

  "${cmd[@]}"
  local rc=$?
  if [[ $rc -eq 3 ]]; then
    echo "[PSLC Gate] RELEASE_FREEZE: Error budget exhausted in '$env'. Aborting release." >&2
    return 3
  elif [[ $rc -eq 2 ]]; then
    echo "[PSLC Gate] HITL required: review risk factors and re-run with PSLC_ALLOW_HIGH_RISK=1." >&2
    return 2
  elif [[ $rc -ne 0 ]]; then
    echo "[PSLC Gate] Pre-deploy check failed (exit=$rc)." >&2
    return "$rc"
  fi
}

ngpowers_post_deploy_gate() {
  local service="$1"
  local env="${2:-prod}"
  local verify_cmd="${3:-}"
  local connector="${4:-}"

  if [[ "${PSLC_GATE:-0}" != "1" && "${PSLC_GATE:-false}" != "true" ]]; then
    return 0
  fi

  local cmd=(ngpowers change post-deploy --service "$service" --env "$env" --json)
  [[ -n "${PSLC_TASK_ID:-}" ]] && cmd+=(--task "$PSLC_TASK_ID")
  [[ -n "$verify_cmd" ]] && cmd+=(--verify-cmd "$verify_cmd")
  [[ -n "$connector" ]] && cmd+=(--connector "$connector")

  "${cmd[@]}"
  local rc=$?
  if [[ $rc -ne 0 ]]; then
    echo "[PSLC Gate] Post-deploy verification DEGRADED for '$service'. Stopping before tag; trigger rollback." >&2
    return "$rc"
  fi
}
