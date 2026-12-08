#!/usr/bin/env bash
# LuckyCat → 阿里云 ECS 原生部署（FastAPI + React web/dist + nginx）。
#
# 从环境变量读取 SSH 凭据（推荐 Cursor Secrets），私钥只写到进程临时文件，
# 退出即删；永不写入仓库。
#
# 必需 Secrets / 环境变量：
#   LUCKYCAT_SSH_HOST          例：8.130.141.78
#   LUCKYCAT_SSH_USER          例：root
#   LUCKYCAT_SSH_PRIVATE_KEY   ed25519 私钥全文（注释 luckycat-deploy）
# 可选：
#   LUCKYCAT_SSH_PORT=22
#   LUCKYCAT_REMOTE_DIR=/opt/luckycat
#   LUCKYCAT_SSH_IDENTITY_FILE=   # 若已有本机私钥文件，可代替 PRIVATE_KEY
#   LUCKYCAT_SKIP_WEB_BUILD=1     # 跳过 npm run build（已有 web/dist 时）
#   LUCKYCAT_RESTART_WATCH=1      # 同时 restart luckycat-watch
set -euo pipefail

need() {
  if [[ -z "${!1:-}" ]]; then
    echo "MISSING_SECRET: $1 — 未配置则拒绝部署（不会假装已上线）" >&2
    exit 2
  fi
}

need LUCKYCAT_SSH_HOST
need LUCKYCAT_SSH_USER

PORT="${LUCKYCAT_SSH_PORT:-22}"
REMOTE_DIR="${LUCKYCAT_REMOTE_DIR:-/opt/luckycat}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

TMP_KEY=""
TMP_TAR=""
cleanup() {
  [[ -n "${TMP_KEY:-}" && -f "$TMP_KEY" ]] && rm -f "$TMP_KEY"
  [[ -n "${TMP_TAR:-}" && -f "$TMP_TAR" ]] && rm -f "$TMP_TAR"
}
trap cleanup EXIT

# ssh 用 -p；scp 用 -P（小写 -p 在 scp 里是 preserve）
SSH_BASE_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=30)
if [[ -n "${LUCKYCAT_SSH_PRIVATE_KEY:-}" ]]; then
  TMP_KEY="$(mktemp)"
  # 保证末尾换行，避免 OpenSSH 拒读
  printf '%s\n' "$LUCKYCAT_SSH_PRIVATE_KEY" >"$TMP_KEY"
  chmod 600 "$TMP_KEY"
  SSH_BASE_OPTS+=(-i "$TMP_KEY")
elif [[ -n "${LUCKYCAT_SSH_IDENTITY_FILE:-}" ]]; then
  SSH_BASE_OPTS+=(-i "$LUCKYCAT_SSH_IDENTITY_FILE")
else
  echo "MISSING_SECRET: LUCKYCAT_SSH_PRIVATE_KEY 或 LUCKYCAT_SSH_IDENTITY_FILE" >&2
  exit 2
fi

SSH=(ssh "${SSH_BASE_OPTS[@]}" -p "$PORT" "${LUCKYCAT_SSH_USER}@${LUCKYCAT_SSH_HOST}")
SCP=(scp "${SSH_BASE_OPTS[@]}" -P "$PORT")

echo "==> SSH probe ${LUCKYCAT_SSH_USER}@${LUCKYCAT_SSH_HOST}"
"${SSH[@]}" 'echo SSH_OK; test -d '"$REMOTE_DIR"'; test -f '"$REMOTE_DIR"'/configs/portfolio.yaml'

if [[ "${LUCKYCAT_SKIP_WEB_BUILD:-}" != "1" ]]; then
  echo "==> build web"
  if [[ ! -d "$ROOT/web/node_modules" ]]; then
    (cd "$ROOT/web" && npm ci)
  fi
  (cd "$ROOT/web" && npm run build)
fi
test -f "$ROOT/web/dist/index.html"

echo "==> pack (exclude .env / portfolio.yaml / internal / data)"
TMP_TAR="$(mktemp -t luckycat-deploy.XXXXXX.tgz)"
tar -C "$ROOT" -czf "$TMP_TAR" \
  --exclude='.git' --exclude='.venv' --exclude='__pycache__' \
  --exclude='configs/portfolio.yaml' \
  --exclude='docs/signals' --exclude='docs/portfolio' \
  --exclude='internal' --exclude='data' --exclude='.env' \
  --exclude='web/node_modules' --exclude='**/node_modules' \
  --exclude='*.pyc' --exclude='.pytest_cache' \
  backend src configs docs scripts alembic alembic.ini requirements.txt \
  web/dist web/package.json web/package-lock.json \
  tests deploy README.md .env.example \
  2>/dev/null || tar -C "$ROOT" -czf "$TMP_TAR" \
  --exclude='.git' --exclude='.venv' --exclude='__pycache__' \
  --exclude='configs/portfolio.yaml' \
  --exclude='docs/signals' --exclude='docs/portfolio' \
  --exclude='internal' --exclude='data' --exclude='.env' \
  --exclude='web/node_modules' --exclude='node_modules' \
  --exclude='*.pyc' --exclude='.pytest_cache' \
  backend src configs docs scripts alembic alembic.ini requirements.txt \
  web/dist web/package.json web/package-lock.json \
  tests deploy README.md .env.example

if tar -tzf "$TMP_TAR" | grep -qE '(^|/)(\.env|configs/portfolio\.yaml)$'; then
  echo "ERROR: tarball unexpectedly contains .env or portfolio.yaml" >&2
  exit 1
fi

echo "==> upload"
"${SCP[@]}" "$TMP_TAR" "${LUCKYCAT_SSH_USER}@${LUCKYCAT_SSH_HOST}:/tmp/luckycat-deploy.tgz"

echo "==> extract + restart"
"${SSH[@]}" bash -s <<EOF
set -euo pipefail
REMOTE='$REMOTE_DIR'
BEFORE_PF=\$(sha256sum "\$REMOTE/configs/portfolio.yaml" | awk '{print \$1}')
BEFORE_ENV=\$(sha256sum "\$REMOTE/.env" | awk '{print \$1}')
mkdir -p /var/tmp/luckycat-deploy-audit
cp -a "\$REMOTE/configs/portfolio.yaml" /var/tmp/luckycat-deploy-audit/portfolio.yaml.bak
cp -a "\$REMOTE/.env" /var/tmp/luckycat-deploy-audit/env.bak
cd "\$REMOTE"
tar -xzf /tmp/luckycat-deploy.tgz
rm -f /tmp/luckycat-deploy.tgz
if [[ ! -f configs/portfolio.yaml ]]; then
  cp -a /var/tmp/luckycat-deploy-audit/portfolio.yaml.bak configs/portfolio.yaml
  echo RESTORED_PORTFOLIO
fi
AFTER_PF=\$(sha256sum "\$REMOTE/configs/portfolio.yaml" | awk '{print \$1}')
AFTER_ENV=\$(sha256sum "\$REMOTE/.env" | awk '{print \$1}')
echo "portfolio_sha \$BEFORE_PF -> \$AFTER_PF"
echo "env_sha \$BEFORE_ENV -> \$AFTER_ENV"
[[ "\$BEFORE_PF" == "\$AFTER_PF" ]] || { echo PORTFOLIO_CHANGED; exit 1; }
[[ "\$BEFORE_ENV" == "\$AFTER_ENV" ]] || { echo ENV_CHANGED; exit 1; }
if grep -qE '贵州茅台|宁德时代|中线样例' configs/portfolio.yaml; then
  echo "ERROR: portfolio.yaml looks like example sample" >&2
  exit 1
fi
chmod 755 "\$REMOTE"
chmod -R a+rX "\$REMOTE/web/dist" 2>/dev/null || true
chmod 600 "\$REMOTE/.env" "\$REMOTE/configs/portfolio.yaml"
mkdir -p "\$REMOTE/internal/notify"
# 安装/更新依赖（忽略环境死代理）
if [[ -x "\$REMOTE/.venv/bin/pip" && -f "\$REMOTE/requirements.txt" ]]; then
  env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY -u all_proxy -u ALL_PROXY \
    "\$REMOTE/.venv/bin/pip" install -q -r "\$REMOTE/requirements.txt" || true
fi
systemctl restart luckycat-api
if [[ '${LUCKYCAT_RESTART_WATCH:-}' == '1' ]]; then
  systemctl restart luckycat-watch || true
fi
sleep 2
systemctl is-active luckycat-api nginx
curl -fsS http://127.0.0.1:8000/healthz
echo
grep -oE 'index-[A-Za-z0-9_-]+\.js' "\$REMOTE/web/dist/index.html" | head -1
EOF

echo "==> DONE  https://ecardaily.top/  (healthz via origin OK if curl above succeeded)"
