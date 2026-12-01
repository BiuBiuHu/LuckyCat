#!/usr/bin/env bash
# 交易日收盘后持仓复盘（供 cron / systemd timer 调用）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
elif [[ -f /opt/luckycat/.venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source /opt/luckycat/.venv/bin/activate
fi

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

export PYTHONPATH="${ROOT}/src${PYTHONPATH:+:$PYTHONPATH}"
export TZ="${TZ:-Asia/Shanghai}"

MODE="${LUCKYCAT_DAILY_MODE:-dry_run}"
EXTRA=()
if [[ "${LUCKYCAT_DAILY_FORCE:-0}" == "1" ]]; then
  EXTRA+=(--force)
fi
if [[ "${LUCKYCAT_DAILY_NOTIFY_ALWAYS:-0}" == "1" ]]; then
  EXTRA+=(--notify-always)
fi
if [[ "${LUCKYCAT_DAILY_NO_NOTIFY:-0}" == "1" ]]; then
  EXTRA+=(--no-notify)
fi

mkdir -p logs
STAMP="$(date +%Y%m%d-%H%M%S)"
LOG="logs/daily-${STAMP}.log"

echo "[run-daily] $(date -Is) mode=${MODE} extra=${EXTRA[*]:-}" | tee -a "$LOG"
python -m luckycat run-daily --mode "$MODE" "${EXTRA[@]}" 2>&1 | tee -a "$LOG"
