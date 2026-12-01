"""刷新 configs/portfolio.yaml 行情，并写出 internal/quotes/latest.json。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from .quotes import refresh_portfolio_quotes

REPO = Path(__file__).resolve().parents[2]
PORTFOLIO = REPO / "configs" / "portfolio.yaml"
QUOTES_OUT = REPO / "internal" / "quotes" / "latest.json"


def main() -> int:
    if not PORTFOLIO.exists():
        example = REPO / "configs" / "portfolio.example.yaml"
        print(f"missing {PORTFOLIO}", file=sys.stderr)
        print(f"copy {example} → configs/portfolio.yaml 后再跑", file=sys.stderr)
        return 1
    data = yaml.safe_load(PORTFOLIO.read_text(encoding="utf-8"))
    updated, payload = refresh_portfolio_quotes(data)
    PORTFOLIO.write_text(
        yaml.safe_dump(updated, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    QUOTES_OUT.parent.mkdir(parents=True, exist_ok=True)
    QUOTES_OUT.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"updated {PORTFOLIO}")
    print(f"wrote {QUOTES_OUT}")
    print(f"fetched_at {payload['fetched_at']}")
    print(f"ok={list(payload['quotes'])} errors={payload['errors']}")
    return 0 if not payload["errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
