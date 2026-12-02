#!/usr/bin/env bash
# 在运行机安装 LuckyCat 盘中盯盘常驻服务（需 root）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
UNIT=/etc/systemd/system/luckycat-watch.service

install -m 644 "$ROOT/deploy/systemd/luckycat-watch.service" "$UNIT"

# 若代码不在 /opt/luckycat，改 service 里的路径
if [[ "$ROOT" != "/opt/luckycat" ]]; then
  sed -i "s|/opt/luckycat|$ROOT|g" "$UNIT"
fi

systemctl daemon-reload
systemctl enable --now luckycat-watch.service
sleep 3
systemctl status luckycat-watch.service --no-pager | head -15 || true
echo "Logs:   journalctl -u luckycat-watch -n 50 --no-pager"
echo "Status: curl -s http://127.0.0.1:8000/api/watch/status"
echo "Stop:   systemctl disable --now luckycat-watch.service"
# 服务没起来时以非零退出
systemctl is-active luckycat-watch.service
