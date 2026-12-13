#!/usr/bin/env bash
# 将 LuckyCat 前后端分离栈部署到阿里云 ECS。
# 需要环境变量（建议来自 Cursor Secrets，勿写入 git / 聊天）：
#   LUCKYCAT_SSH_HOST
#   LUCKYCAT_SSH_USER
#   LUCKYCAT_SSH_PRIVATE_KEY   # 私钥全文，或改用已配置的 ssh-agent / IdentityFile
# 可选：
#   LUCKYCAT_SSH_PORT=22
#   LUCKYCAT_REMOTE_DIR=/opt/luckycat
#   LUCKYCAT_HTTP_PORT=8080
set -euo pipefail

need() {
  if [[ -z "${!1:-}" ]]; then
    echo "MISSING_SECRET: $1  — 未配置则拒绝部署（不会假装已上线）" >&2
    exit 2
  fi
}

need LUCKYCAT_SSH_HOST
need LUCKYCAT_SSH_USER

PORT="${LUCKYCAT_SSH_PORT:-22}"
REMOTE_DIR="${LUCKYCAT_REMOTE_DIR:-/opt/luckycat}"
HTTP_PORT="${LUCKYCAT_HTTP_PORT:-8080}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

TMP_KEY=""
cleanup() {
  if [[ -n "$TMP_KEY" && -f "$TMP_KEY" ]]; then
    rm -f "$TMP_KEY"
  fi
}
trap cleanup EXIT

SSH_OPTS=(-o StrictHostKeyChecking=accept-new -p "$PORT")
# scp 用 -P 指定端口（-p 是保留时间戳，会把端口号当成路径）
SCP_OPTS=(-o StrictHostKeyChecking=accept-new -P "$PORT")
if [[ -n "${LUCKYCAT_SSH_PRIVATE_KEY:-}" ]]; then
  TMP_KEY="$(mktemp)"
  printf '%s\n' "$LUCKYCAT_SSH_PRIVATE_KEY" >"$TMP_KEY"
  chmod 600 "$TMP_KEY"
  SSH_OPTS+=(-i "$TMP_KEY")
  SCP_OPTS+=(-i "$TMP_KEY")
elif [[ -n "${LUCKYCAT_SSH_IDENTITY_FILE:-}" ]]; then
  SSH_OPTS+=(-i "$LUCKYCAT_SSH_IDENTITY_FILE")
  SCP_OPTS+=(-i "$LUCKYCAT_SSH_IDENTITY_FILE")
else
  echo "MISSING_SECRET: LUCKYCAT_SSH_PRIVATE_KEY 或 LUCKYCAT_SSH_IDENTITY_FILE" >&2
  exit 2
fi

SSH=(ssh "${SSH_OPTS[@]}" "${LUCKYCAT_SSH_USER}@${LUCKYCAT_SSH_HOST}")
SCP=(scp "${SCP_OPTS[@]}")

echo "==> remote prep $REMOTE_DIR"
"${SSH[@]}" "sudo mkdir -p '$REMOTE_DIR' && sudo chown -R \$(whoami): '$REMOTE_DIR' && command -v docker >/dev/null"

echo "==> pack & upload"
TAR="$(mktemp -d)/luckycat.tgz"
# 排除运行时数据，避免覆盖线上 signals / portfolio 看板 / internal runs
tar -C "$ROOT" -czf "$TAR" \
  --exclude='.git' --exclude='.venv' --exclude='__pycache__' \
  --exclude='configs/portfolio.yaml' \
  --exclude='docs/signals' \
  --exclude='docs/portfolio' \
  --exclude='internal' \
  --exclude='data' \
  --exclude='.env' \
  --exclude='*.pyc' \
  backend frontend src configs docs deploy docker-compose.yml requirements.txt README.md \
  alembic alembic.ini scripts tests
"${SCP[@]}" "$TAR" "${LUCKYCAT_SSH_USER}@${LUCKYCAT_SSH_HOST}:/tmp/luckycat.tgz"

echo "==> extract & compose up"
"${SSH[@]}" bash -s <<EOF
set -euo pipefail
cd '$REMOTE_DIR'
# 解压前备份运行数据时间戳清单（便于核对是否被覆盖）
mkdir -p /var/tmp/luckycat-deploy-audit
find docs/signals docs/portfolio internal -type f 2>/dev/null \
  | head -200 > /var/tmp/luckycat-deploy-audit/before.txt || true
tar -xzf /tmp/luckycat.tgz
mkdir -p docs/signals docs/portfolio internal/runs internal/conversations data
# nginx 用户需穿越 $REMOTE_DIR 才能读 frontend；tar 可能把顶层收成 700 → 公网 404
chmod 755 '$REMOTE_DIR'
chmod -R a+rX '$REMOTE_DIR/frontend' || true
if [[ -f '$REMOTE_DIR/.env' ]]; then chmod 600 '$REMOTE_DIR/.env'; fi
# 真实仓禁止用 example 覆盖；仅缺失时从 example 建占位并告警
if [[ ! -f configs/portfolio.yaml ]]; then
  echo "WARN: configs/portfolio.yaml missing — seeding placeholder from example (replace with real portfolio)"
  cp configs/portfolio.example.yaml configs/portfolio.yaml
elif grep -q '贵州茅台\|宁德时代\|中线样例' configs/portfolio.yaml 2>/dev/null; then
  echo "ERROR: configs/portfolio.yaml looks like example sample — refuse to keep running until replaced with real holdings"
  exit 1
fi
export LUCKYCAT_HTTP_PORT='$HTTP_PORT'
export LUCKYCAT_PORTFOLIO_FILE=./configs/portfolio.yaml
# 原生部署优先；有 docker 再 compose
if [[ -f /etc/systemd/system/luckycat-api.service ]]; then
  systemctl restart luckycat-api || true
elif command -v docker >/dev/null 2>&1; then
  docker compose up -d --build
  docker compose ps
fi
curl -fsS "http://127.0.0.1:${HTTP_PORT}/healthz" || curl -fsS "http://127.0.0.1/api/status" || curl -fsS "http://127.0.0.1:${HTTP_PORT}/api/status" || true
# 静态首页可达性（本机 nginx → frontend）
curl -fsS -o /dev/null -w 'origin_/:%{http_code}\n' -H 'Host: ecardaily.top' http://127.0.0.1/ || true
curl -fsS -o /dev/null -w 'origin_console_redirect:%{http_code}\n' -H 'Host: ecardaily.top' http://127.0.0.1/console/ || true
EOF

echo "==> DONE（请用 ECS 公网 IP:${HTTP_PORT} 访问；本脚本不修改安全组）"
echo "URL hint: http://${LUCKYCAT_SSH_HOST}:${HTTP_PORT}/"
