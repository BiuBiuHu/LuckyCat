"""AkShare / 公开源新闻拉取（单票）。

优先 `stock_news_em`（东财个股新闻，含标题/来源/链接）。
失败写入 gaps，不抛崩整条流水线。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import akshare as ak

TZ = timezone(timedelta(hours=8))


def _plain_code(code: str) -> str:
    return code.split(".")[0]


def _sentiment_heuristic(title: str, content: str) -> str:
    text = f"{title} {content}"
    neg = ("跌停", "亏损", "立案", "处罚", "减持", "质押", "风险提示", "下滑", "暴跌")
    pos = ("中标", "大单", "签约", "增长", "回购", "增持", "突破", "超预期")
    n = sum(1 for w in neg if w in text)
    p = sum(1 for w in pos if w in text)
    if p > n and p > 0:
        return "偏多"
    if n > p and n > 0:
        return "偏空"
    return "中性"


def fetch_stock_news_em(code: str, *, limit: int = 8) -> dict[str, Any]:
    """返回 analyst-news 可用结构；每条必须带 source/url（无则进 gaps）。"""
    plain = _plain_code(code)
    gaps: list[str] = []
    items: list[dict[str, Any]] = []
    try:
        df = ak.stock_news_em(symbol=plain)
    except Exception as e:  # noqa: BLE001
        return {
            "code": code,
            "items": [],
            "summary": "",
            "gaps": [f"stock_news_em 失败: {e}"],
            "source": "akshare.stock_news_em",
            "fetched_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
        }

    if df is None or getattr(df, "empty", True):
        gaps.append("stock_news_em 无返回行")
    else:
        for _, row in df.head(limit).iterrows():
            title = str(row.get("新闻标题") or "").strip()
            content = str(row.get("新闻内容") or "").strip()
            source = str(row.get("文章来源") or "").strip()
            url = str(row.get("新闻链接") or "").strip()
            published = str(row.get("发布时间") or "").strip()
            if not title:
                continue
            if not (source or url):
                gaps.append(f"缺来源: {title[:40]}")
                continue
            items.append(
                {
                    "title": title,
                    "source": source or "eastmoney",
                    "url": url,
                    "published_at": published,
                    "snippet": content[:180],
                    "sentiment": _sentiment_heuristic(title, content),
                }
            )

    if not items and not gaps:
        gaps.append("未解析到带来源的新闻条目")

    # 一句话事实摘要（不荐股）
    if items:
        tops = "；".join(f"{it['title'][:36]}({it['source']})" for it in items[:3])
        summary = f"近讯 {len(items)} 条，例如：{tops}"
    else:
        summary = "未取得可用新闻事实"

    return {
        "code": code,
        "items": items,
        "summary": summary,
        "gaps": gaps,
        "source": "akshare.stock_news_em",
        "fetched_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def fetch_news_for_code(code: str, *, limit: int = 8) -> dict[str, Any]:
    return fetch_stock_news_em(code, limit=limit)
