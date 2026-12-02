#!/usr/bin/env bash
# 经阿里云 Workbench CLI 部署到 ECS（可不依赖公网 SSH）。
# 先: bash deploy/aliyun/workbench-auth.sh
# 默认目标（用户截图机器）：
#   region=cn-wulanchabu  instance=i-0jlhpu6mpbzqhh26j1f6
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
REGION="${LUCKYCAT_ALIYUN_REGION:-cn-wulanchabu}"
INSTANCE_ID="${LUCKYCAT_ECS_INSTANCE_ID:-i-0jlhpu6mpbzqhh26j1f6}"
REMOTE_DIR="${LUCKYCAT_REMOTE_DIR:-/opt/luckycat}"
HTTP_PORT="${LUCKYCAT_HTTP_PORT:-8080}"
USER_NAME="${LUCKYCAT_ECS_USER:-root}"

if [[ ! -f "$HOME/.workbench/config.json" ]]; then
  echo "MISSING_AUTH: 先运行 bash deploy/aliyun/workbench-auth.sh" >&2
  exit 2
fi

WB=(workbench -r "$REGION" -i "$INSTANCE_ID" -u "$USER_NAME")

echo "==> probe instance"
workbench exec -r "$REGION" -i "$INSTANCE_ID" -u "$USER_NAME" -c "uname -a && free -h | head -2" --timeout 60

echo "==> ensure docker"
workbench exec -r "$REGION" -i "$INSTANCE_ID" -u "$USER_NAME" --timeout 300 -c "
set -e
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker || true
docker version >/dev/null
command -v docker
"

echo "==> pack"
TAR="$(mktemp /tmp/luckycat-XXXXXX.tgz)"
# 排除运行时数据，避免覆盖线上 signals / portfolio 看板 / internal
tar -C "$ROOT" -czf "$TAR" \
  --exclude='.git' --exclude='.venv' --exclude='__pycache__' \
  --exclude='configs/portfolio.yaml' \
  --exclude='docs/signals' \
  --exclude='docs/portfolio' \
  --exclude='internal' \
  --exclude='data' \
  --exclude='.env' \
  --exclude='*.pyc' \
  backend frontend src configs docs docker-compose.yml requirements.txt README.md

echo "==> upload $TAR"
workbench upload -r "$REGION" -i "$INSTANCE_ID" -u "$USER_NAME" -f \
  "$TAR" /tmp/luckycat.tgz

echo "==> extract + compose"
workbench exec -r "$REGION" -i "$INSTANCE_ID" -u "$USER_NAME" --timeout 600 -c "
set -e
mkdir -p '$REMOTE_DIR'
cd '$REMOTE_DIR'
tar -xzf /tmp/luckycat.tgz
mkdir -p docs/signals docs/portfolio internal/runs internal/conversations data
if [ ! -f configs/portfolio.yaml ]; then
  cp configs/portfolio.example.yaml configs/portfolio.yaml
fi
export LUCKYCAT_HTTP_PORT='$HTTP_PORT'
export LUCKYCAT_PORTFOLIO_FILE=./configs/portfolio.yaml
if [ -f /etc/systemd/system/luckycat-api.service ]; then
  systemctl restart luckycat-api || true
elif command -v docker >/dev/null 2>&1; then
  docker compose up -d --build
  docker compose ps
fi
curl -fsS http://127.0.0.1:${HTTP_PORT}/healthz || curl -fsS http://127.0.0.1/api/status || curl -fsS http://127.0.0.1:${HTTP_PORT}/api/status || true
"

rm -f "$TAR"
PUBLIC_HINT="${LUCKYCAT_SSH_HOST:-8.130.141.78}"
echo "==> DONE（请确认安全组放行 TCP ${HTTP_PORT}）"
echo "公网访问提示: http://${PUBLIC_HINT}:${HTTP_PORT}/"
