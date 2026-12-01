#!/usr/bin/env bash
# 在运行机安装 LuckyCat 日更 timer（需 root）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
UNIT_DIR=/etc/systemd/system

install -m 644 "$ROOT/deploy/systemd/luckycat-daily.service" "$UNIT_DIR/luckycat-daily.service"
install -m 644 "$ROOT/deploy/systemd/luckycat-daily.timer" "$UNIT_DIR/luckycat-daily.timer"

# 若代码不在 /opt/luckycat，改 service 里 WorkingDirectory / ExecStart
if [[ "$ROOT" != "/opt/luckycat" ]]; then
  sed -i "s|/opt/luckycat|$ROOT|g" "$UNIT_DIR/luckycat-daily.service"
fi

systemctl daemon-reload
systemctl enable --now luckycat-daily.timer
systemctl status luckycat-daily.timer --no-pager | head -20
echo "Next: systemctl list-timers luckycat-daily.timer"
echo "Manual: systemctl start luckycat-daily.service"
