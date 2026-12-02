#!/usr/bin/env python3
"""按 LUCKYCAT_RUN_RETENTION_DAYS 清理过期 runs（SQL + 文件）。

可挂 cron / systemd timer::

    PYTHONPATH=src python scripts/purge_old_runs_sql.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from luckycat.run_store import purge_old_runs, retention_days  # noqa: E402


def main() -> int:
    result = purge_old_runs(days=retention_days())
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
