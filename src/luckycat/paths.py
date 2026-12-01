from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIGS = REPO_ROOT / "configs"
DOCS = REPO_ROOT / "docs"
INTERNAL = REPO_ROOT / "internal"
DATA = REPO_ROOT / "data"
PROMPTS = DOCS / "prompts" / "signal"
PORTFOLIO = CONFIGS / "portfolio.yaml"
PORTFOLIO_EXAMPLE = CONFIGS / "portfolio.example.yaml"
QUOTES_LATEST = INTERNAL / "quotes" / "latest.json"
SIGNALS = DOCS / "signals"
PORTFOLIO_BOARDS = DOCS / "portfolio"
