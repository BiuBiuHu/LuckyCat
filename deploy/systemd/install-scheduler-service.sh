#!/usr/bin/env bash
# 安装用户定时任务常驻服务（依赖 Postgres）
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
UNIT=/etc/systemd/system/luckycat-scheduler.service
SRC="$REPO/deploy/systemd/luckycat-scheduler.service"
DEPLOY_USER="${LUCKYCAT_DEPLOY_USER:-}"
if [[ -z "$DEPLOY_USER" ]]; then
  # 与已安装的 watch 单元对齐；否则用当前用户
  if [[ -f /etc/systemd/system/luckycat-watch.service ]]; then
    DEPLOY_USER="$(awk -F= '/^User=/{print $2; exit}' /etc/systemd/system/luckycat-watch.service || true)"
  fi
fi
DEPLOY_USER="${DEPLOY_USER:-$(whoami)}"
install -m 644 "$SRC" "$UNIT"
sed -i "s|User=__DEPLOY_USER__|User=${DEPLOY_USER}|g" "$UNIT"
if [[ "$REPO" != "/opt/luckycat" ]]; then
  sed -i "s|/opt/luckycat|$REPO|g" "$UNIT"
fi
systemctl daemon-reload
systemctl enable --now luckycat-scheduler.service
systemctl status luckycat-scheduler.service --no-pager | head -20
