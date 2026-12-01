#!/usr/bin/env bash
# Bootstrap LuckyCat on the Shanghai Mac self-hosted worker.
# Prefer ~/code/LuckyCat when ~/code already exists; else ~/ashare-signal/LuckyCat.
set -euo pipefail

export TZ=Asia/Shanghai

HOME_DIR="${HOME:-}"
if [[ -z "$HOME_DIR" ]]; then
  echo "FAIL: HOME not set" >&2
  exit 1
fi

if [[ -d "$HOME_DIR/code" ]]; then
  INSTALL_ROOT="$HOME_DIR/code/LuckyCat"
else
  INSTALL_ROOT="$HOME_DIR/ashare-signal/LuckyCat"
  mkdir -p "$HOME_DIR/ashare-signal"
fi

echo "install_root=$INSTALL_ROOT"

STORE_EXPORT="${LUCKYCAT_EXPORT:-}"
# Default Project Store export path when running inside a Cursor agent on this machine
if [[ -z "$STORE_EXPORT" ]]; then
  for cand in \
    /cursor/stores/*/export \
    "$HOME_DIR"/.cursor/stores/*/export; do
    if [[ -d "$cand/LuckyCat" ]]; then
      STORE_EXPORT="$cand"
      break
    fi
  done
fi

mkdir -p "$(dirname "$INSTALL_ROOT")"

have_remote_commits() {
  local out
  out="$(git ls-remote https://github.com/BiuBiuHu/LuckyCat.git HEAD 2>/dev/null || true)"
  [[ -n "$out" ]]
}

seed_from_store_or_fail() {
  if [[ -n "$STORE_EXPORT" && -d "$STORE_EXPORT/LuckyCat" ]]; then
    echo "Seeding from Project Store export: $STORE_EXPORT/LuckyCat"
    mkdir -p "$INSTALL_ROOT"
    cp -a "$STORE_EXPORT/LuckyCat"/. "$INSTALL_ROOT"/
    return 0
  fi
  if [[ -n "$STORE_EXPORT" && -f "$STORE_EXPORT/LuckyCat-full.tgz" ]]; then
    echo "Seeding from tarball: $STORE_EXPORT/LuckyCat-full.tgz"
    mkdir -p "$INSTALL_ROOT"
    tar -xzf "$STORE_EXPORT/LuckyCat-full.tgz" -C "$(dirname "$INSTALL_ROOT")"
    # tarball contains top-level LuckyCat/
    return 0
  fi
  echo "FAIL: GitHub BiuBiuHu/LuckyCat is empty and no local Store export/tarball found." >&2
  echo "Cloud push is blocked (no write credentials). Re-run after push, or provide LUCKYCAT_EXPORT." >&2
  exit 2
}

if [[ -d "$INSTALL_ROOT/.git" ]]; then
  echo "Existing git checkout; pulling..."
  git -C "$INSTALL_ROOT" fetch --all --prune || true
  git -C "$INSTALL_ROOT" checkout cursor/holdings-realtime-ui-853e 2>/dev/null \
    || git -C "$INSTALL_ROOT" checkout main 2>/dev/null \
    || true
  git -C "$INSTALL_ROOT" pull --ff-only || true
elif have_remote_commits; then
  echo "Cloning https://github.com/BiuBiuHu/LuckyCat.git"
  git clone https://github.com/BiuBiuHu/LuckyCat.git "$INSTALL_ROOT"
  git -C "$INSTALL_ROOT" fetch origin cursor/holdings-realtime-ui-853e:cursor/holdings-realtime-ui-853e 2>/dev/null || true
  git -C "$INSTALL_ROOT" checkout cursor/holdings-realtime-ui-853e 2>/dev/null || true
else
  echo "Remote empty — using local seed (cloud commits not on GitHub)."
  seed_from_store_or_fail
  if [[ ! -d "$INSTALL_ROOT/.git" ]]; then
    if [[ -n "$STORE_EXPORT" && -f "$STORE_EXPORT/LuckyCat-cursor-holdings-realtime-ui-853e.bundle" ]]; then
      git clone "$STORE_EXPORT/LuckyCat-cursor-holdings-realtime-ui-853e.bundle" "$INSTALL_ROOT"
      git -C "$INSTALL_ROOT" checkout cursor/holdings-realtime-ui-853e
      git -C "$INSTALL_ROOT" remote remove origin 2>/dev/null || true
      git -C "$INSTALL_ROOT" remote add origin https://github.com/BiuBiuHu/LuckyCat.git
    else
      git -C "$INSTALL_ROOT" init -b main
      git -C "$INSTALL_ROOT" add -A
      git -C "$INSTALL_ROOT" commit -m "chore: seed LuckyCat from Project Store (GitHub was empty)" || true
      git -C "$INSTALL_ROOT" remote add origin https://github.com/BiuBiuHu/LuckyCat.git || true
    fi
  fi
fi

cd "$INSTALL_ROOT"

# Optional: push cloud branch from Mac if credentials exist
if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  echo "gh auth present — attempting push of cursor/holdings-realtime-ui-853e + main"
  git push -u origin cursor/holdings-realtime-ui-853e 2>&1 || true
  git push -u origin HEAD:main 2>&1 || true
elif git ls-remote --exit-code origin >/dev/null 2>&1; then
  echo "Trying git push (may fail if unauthenticated)..."
  GIT_TERMINAL_PROMPT=0 git push -u origin cursor/holdings-realtime-ui-853e 2>&1 || true
else
  echo "Note: cannot verify remote; skip push"
fi

python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -U pip
pip install -r requirements.txt

if [[ ! -f configs/portfolio.yaml ]]; then
  cp configs/portfolio.example.yaml configs/portfolio.yaml
  echo "Created configs/portfolio.yaml from example"
fi

mkdir -p scripts logs
cat > scripts/start-ui.sh <<'EOS'
#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export TZ=Asia/Shanghai
export PYTHONPATH=src
exec "$ROOT/.venv/bin/python" -m luckycat ui --host 127.0.0.1 --port 8765
EOS
chmod +x scripts/start-ui.sh

PLIST_DIR="$HOME_DIR/Library/LaunchAgents"
PLIST="$PLIST_DIR/com.luckycat.ui.plist"
mkdir -p "$PLIST_DIR"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.luckycat.ui</string>
  <key>WorkingDirectory</key>
  <string>$INSTALL_ROOT</string>
  <key>ProgramArguments</key>
  <array>
    <string>$INSTALL_ROOT/scripts/start-ui.sh</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>TZ</key>
    <string>Asia/Shanghai</string>
    <key>PYTHONPATH</key>
    <string>src</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$INSTALL_ROOT/logs/ui.stdout.log</string>
  <key>StandardErrorPath</key>
  <string>$INSTALL_ROOT/logs/ui.stderr.log</string>
</dict>
</plist>
EOF

# Load launchd if on macOS; otherwise just start in background via script
if [[ "$(uname -s)" == "Darwin" ]]; then
  launchctl bootout "gui/$(id -u)/com.luckycat.ui" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null \
    || launchctl load -w "$PLIST" 2>/dev/null \
    || true
  launchctl kickstart -k "gui/$(id -u)/com.luckycat.ui" 2>/dev/null || true
fi

# Always ensure UI is up for verification
if ! curl -fsS "http://127.0.0.1:8765/api/holdings" >/dev/null 2>&1; then
  nohup "$INSTALL_ROOT/scripts/start-ui.sh" >"$INSTALL_ROOT/logs/ui.stdout.log" 2>"$INSTALL_ROOT/logs/ui.stderr.log" &
  echo $! >"$INSTALL_ROOT/logs/ui.pid"
  sleep 2
fi

echo "=== holdings ==="
curl -fsS "http://127.0.0.1:8765/api/holdings" | python3 -m json.tool | head -80

# Optional dry_run portfolio once
PYTHONPATH=src .venv/bin/python -m luckycat run-portfolio || true

echo "DONE install_root=$INSTALL_ROOT"
echo "UI: http://127.0.0.1:8765  start: $INSTALL_ROOT/scripts/start-ui.sh  launchd: $PLIST"
