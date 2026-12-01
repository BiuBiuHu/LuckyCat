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
if [[ -n "${LUCKYCAT_SSH_PRIVATE_KEY:-}" ]]; then
  TMP_KEY="$(mktemp)"
  printf '%s\n' "$LUCKYCAT_SSH_PRIVATE_KEY" >"$TMP_KEY"
  chmod 600 "$TMP_KEY"
  SSH_OPTS+=(-i "$TMP_KEY")
elif [[ -n "${LUCKYCAT_SSH_IDENTITY_FILE:-}" ]]; then
  SSH_OPTS+=(-i "$LUCKYCAT_SSH_IDENTITY_FILE")
else
  echo "MISSING_SECRET: LUCKYCAT_SSH_PRIVATE_KEY 或 LUCKYCAT_SSH_IDENTITY_FILE" >&2
  exit 2
fi

SSH=(ssh "${SSH_OPTS[@]}" "${LUCKYCAT_SSH_USER}@${LUCKYCAT_SSH_HOST}")
SCP=(scp "${SSH_OPTS[@]}")

echo "==> remote prep $REMOTE_DIR"
"${SSH[@]}" "sudo mkdir -p '$REMOTE_DIR' && sudo chown -R \$(whoami): '$REMOTE_DIR' && command -v docker >/dev/null"

echo "==> pack & upload"
TAR="$(mktemp -d)/luckycat.tgz"
tar -C "$ROOT" -czf "$TAR" \
  --exclude='.git' --exclude='.venv' --exclude='__pycache__' \
  --exclude='configs/portfolio.yaml' \
  backend frontend src configs docs docker-compose.yml requirements.txt README.md
"${SCP[@]}" "$TAR" "${LUCKYCAT_SSH_USER}@${LUCKYCAT_SSH_HOST}:/tmp/luckycat.tgz"

echo "==> extract & compose up"
"${SSH[@]}" bash -s <<EOF
set -euo pipefail
cd '$REMOTE_DIR'
tar -xzf /tmp/luckycat.tgz
if [[ ! -f configs/portfolio.yaml ]]; then
  cp configs/portfolio.example.yaml configs/portfolio.yaml
fi
export LUCKYCAT_HTTP_PORT='$HTTP_PORT'
export LUCKYCAT_PORTFOLIO_FILE=./configs/portfolio.yaml
docker compose up -d --build
docker compose ps
curl -fsS "http://127.0.0.1:${HTTP_PORT}/healthz" || curl -fsS "http://127.0.0.1:${HTTP_PORT}/api/status" || true
EOF

echo "==> DONE（请用 ECS 公网 IP:${HTTP_PORT} 访问；本脚本不修改安全组）"
echo "URL hint: http://${LUCKYCAT_SSH_HOST}:${HTTP_PORT}/"
