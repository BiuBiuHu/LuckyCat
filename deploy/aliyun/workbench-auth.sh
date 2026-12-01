#!/usr/bin/env bash
# 用环境变量写入 ~/.workbench/config.json（非交互；勿把 AK 写进 git / 聊天）
# 支持：
#   ALIBABA_CLOUD_ACCESS_KEY_ID + ALIBABA_CLOUD_ACCESS_KEY_SECRET
#   或 LUCKYCAT_ALIYUN_AK_ID + LUCKYCAT_ALIYUN_AK_SECRET
set -euo pipefail

AK_ID="${ALIBABA_CLOUD_ACCESS_KEY_ID:-${LUCKYCAT_ALIYUN_AK_ID:-}}"
AK_SECRET="${ALIBABA_CLOUD_ACCESS_KEY_SECRET:-${LUCKYCAT_ALIYUN_AK_SECRET:-}}"
REGION="${LUCKYCAT_ALIYUN_REGION:-cn-wulanchabu}"

if [[ -z "$AK_ID" || -z "$AK_SECRET" ]]; then
  echo "MISSING_SECRET: 需要 ALIBABA_CLOUD_ACCESS_KEY_ID/SECRET（或 LUCKYCAT_ALIYUN_AK_ID/SECRET）" >&2
  echo "请放到 Cursor Secrets，不要贴到聊天。" >&2
  exit 2
fi

export AK_ID AK_SECRET
mkdir -p "$HOME/.workbench"
python3 - <<'PY'
import json, os
from pathlib import Path
cfg = {
  "current": "default",
  "profiles": {
    "default": {
      "mode": "AK",
      "access_key_id": os.environ["AK_ID"],
      "access_key_secret": os.environ["AK_SECRET"],
      "language": "zh",
    }
  },
}
path = Path.home() / ".workbench" / "config.json"
path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
path.chmod(0o600)
print(f"wrote {path} (mode=AK)")
PY

echo "试探: workbench list ecs -r $REGION"
workbench list ecs -r "$REGION" -o json | head -c 4000
echo
